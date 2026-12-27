"""Run one scan (or loop): fetch listings, score them, alert on new finds."""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

from . import sources
from .notify import dispatch, line, stars
from . import photocolor
from .scoring import TIER_EMOJI, Listing, Verdict, evaluate, is_maybe, load_guide, match, _any

ROOT = Path(__file__).resolve().parent.parent


def log(*a):
    print(datetime.now().strftime("%H:%M:%S"), *a, file=sys.stderr, flush=True)


def load_state(path: Path) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text())
        except json.JSONDecodeError:
            pass
    return {"seen": {}}


def estate_verdict(l: Listing, cfg: dict) -> Verdict | None:
    strong = set(b.lower() for b in cfg.get("estate_strong_brands", []))
    hits = getattr(l, "brand_hits", [])
    audio = getattr(l, "audio_hits", [])
    # High-end brand names in an estate sale are a strong signal; other brands/words are weaker.
    if hits:
        tier = "RARE" if any(b.lower() in strong for b in hits) else "CHECK"
        snippet = _snippet(l.description, hits[0])
        return Verdict(tier, l, None, reason=f"Estate sale mentions {', '.join(hits)}: “{snippet}”")
    if any(w in audio for w in ["stereo", "receiver", "turntable", "reel to reel", "reel-to-reel",
                                "amplifier", "hi-fi", "hifi", "audiophile", "tube amp", "console stereo"]):
        snippet = _snippet(l.description, audio[0])
        return Verdict("CHECK", l, None, reason=f"Estate sale mentions {', '.join(audio[:4])}: “{snippet}”")
    return None


def _snippet(text, word, n=90):
    i = text.lower().find(word.lower())
    if i < 0:
        return text[:n * 2]
    return ("…" if i > n else "") + text[max(0, i - n): i + n].strip() + "…"


def collect(cfg: dict, only: set | None, state: dict, dry_run: bool = False) -> list[Listing]:
    sc, terms = cfg["sources"], cfg["search_terms"]
    brands = cfg["priority_brands"] + cfg["watch_brands"]
    jobs = {
        "craigslist": lambda: sources.craigslist(cfg, terms),
        "ebay_local": lambda: sources.ebay(cfg, terms, local=True),
        "ebay_shipped": lambda: sources.ebay(cfg, [t for t in terms if "vintage" not in t], local=False),
        "estatesales": lambda: sources.estatesales(cfg, brands),
        "shopgoodwill": lambda: sources.shopgoodwill(cfg, [t for t in terms if "vintage" not in t]),
    }
    if sc.get("fb_email", {}).get("enabled"):
        from .fbmail import fb_email
        jobs["fb_email"] = lambda: fb_email(cfg)
    if sc.get("phone_inbox", {}).get("enabled"):
        from .phoneinbox import phone_inbox
        jobs["phone_inbox"] = lambda: phone_inbox(cfg, state)
    if sc.get("fb_search", {}).get("enabled"):
        from .fbsearch import fb_search, in_hours
        if only or in_hours(sc["fb_search"]["hours"]):
            jobs["fb_search"] = lambda: fb_search(cfg, state, log, dry_run)
    if sc.get("facebook", {}).get("enabled"):
        from .facebook import facebook
        jobs["facebook"] = lambda: facebook(cfg, terms[:8])
    out = []
    for name, fn in jobs.items():
        if only and name not in only:
            continue
        if not sc.get(name, {}).get("enabled", False):
            continue
        every = sc[name].get("every_minutes", 0)
        last = state.setdefault("last_run", {}).get(name, 0)
        if not only and every and time.time() - last < every * 60 - 90:
            continue
        t = time.time()
        try:
            got = fn()
            log(f"{name}: {len(got)} listings ({time.time() - t:.0f}s)")
            out += got
            state["last_run"][name] = t
        except Exception as ex:  # noqa: BLE001
            log(f"{name}: skipped ({ex})")
    return out


def write_report(verdicts: list[Verdict], path: Path):
    """A simple HTML page of everything currently flagged, best first."""
    rows = []
    for v in verdicts:
        l, e = v.listing, v.entry
        price = "?" if l.price is None else ("FREE" if l.price == 0 else f"${l.price:,.0f}")
        market = f"${e.low:,.0f}–{e.high:,.0f}" if e else "–"
        keep = f"{stars(e.keeper)} {e.keeper}/10" if e else "–"
        profit = f"${v.est_profit:,.0f}" if v.est_profit is not None else "–"
        img = f'<img src="{html.escape(l.image)}" loading="lazy">' if l.image else ""
        warn = f'<div class="warn">⚠️ {html.escape(", ".join(v.cautions))}</div>' if v.cautions else ""
        rows.append(f"""<tr><td>{img}</td><td><b>{TIER_EMOJI[v.tier]} {v.tier}</b></td>
<td><a href="{html.escape(l.url)}" target="_blank">{html.escape(l.title)}</a><div class="r">{html.escape(v.reason)}</div>{warn}</td>
<td>{price}</td><td>{market}</td><td>{profit}</td><td>{keep}</td><td>{html.escape(l.source)}<br><small>{html.escape(l.location)}</small></td></tr>""")
    now = datetime.now().strftime("%b %d, %Y %I:%M %p")
    path.write_text(f"""<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Vintage audio finds</title><style>
body{{font-family:system-ui,sans-serif;margin:16px;color:#222}} table{{border-collapse:collapse;width:100%}}
td,th{{border-bottom:1px solid #eee;padding:6px;vertical-align:top;text-align:left;font-size:14px}}
img{{width:110px;border-radius:6px}} .r{{color:#555;font-size:13px}} .warn{{color:#a60;font-size:13px}}
</style></head><body><h2>Vintage audio finds near Scottsdale</h2><p>Updated {now}. {len(verdicts)} flagged listings.</p>
<table><tr><th></th><th>Tier</th><th>Listing</th><th>Ask</th><th>Market</th><th>Flip profit</th><th>Keeper</th><th>Where</th></tr>
{''.join(rows)}</table></body></html>""", encoding="utf-8")


def send_maybes_digest(cfg: dict, state: dict, dry_run: bool):
    """During the day (Arizona time), each scan pushes any NEW maybes as one grouped alert.
    Overnight finds wait for the first scan after the start hour. Nothing is sent when empty."""
    import datetime as dt
    d = cfg.get("daily_maybes", {})
    now_az = dt.datetime.now(dt.timezone(dt.timedelta(hours=-7)))
    start, end = d.get("hours", [7, 22])
    if not d.get("enabled") or not (start <= now_az.hour < end):
        return
    items = list(state.get("maybes", {}).items())
    if not items:
        return
    log(f"maybes: {len(items)} new item(s)")
    if dry_run:
        return
    today = now_az.strftime("%Y-%m-%d")
    sent = state.setdefault("maybes_sent", {})
    for k, _ in items:
        sent[k] = today
    state["maybes"] = {}
    if len(sent) > 5000:
        for k in sorted(sent, key=sent.get)[:2000]:
            sent.pop(k)
    import os
    import requests
    topic = (os.getenv(cfg["notify"]["ntfy_topic_env"]) or "").strip()
    if not topic:
        return
    items.sort(key=lambda kv: kv[1]["price"] or 0)
    lines = []
    for _, it in items[:20]:
        p = "FREE" if it["price"] == 0 else f"${it['price']:,.0f}"
        flag = " 📷 photo looks black-face" if it.get("photo_black") else ""
        lines.append(f"• {p} {it['title'][:60]} ({it['where']}){flag}\n  {it['url']}")
    more = f"\n+{len(items) - 20} more" if len(items) > 20 else ""
    try:
        requests.post("https://ntfy.sh/", timeout=15, json={
            "topic": topic, "priority": 2, "tags": ["mag"],
            "title": f"🔎 {len(items)} new Craigslist maybe{'s' if len(items) > 1 else ''} (under ${d.get('max_price', 150)})",
            "message": "\n".join(lines)[:3900] + more})
    except Exception as ex:  # noqa: BLE001
        log(f"maybes push failed: {ex}")


def run_once(args) -> list[Verdict]:
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    guide = load_guide(yaml.safe_load((ROOT / "price_guide.yaml").read_text()))
    state_path = ROOT / "state" / "seen.json"
    state_path.parent.mkdir(exist_ok=True)
    state = load_state(state_path)
    seen = state["seen"]

    listings = collect(cfg, set(args.sources.split(",")) if args.sources else None, state,
                       args.dry_run)
    watch = state.setdefault("watch", {})
    now_iso = datetime.now(timezone.utc).isoformat()
    pd = cfg.get("price_drops", {})
    drop_pct, drop_min = pd.get("min_drop_pct", 5) / 100, pd.get("min_drop_dollars", 20)
    current, new = [], []
    dupes = set()
    for l in listings:
        # Same item cross-posted (same title and price) counts once.
        sig = (re.sub(r"\W+", "", l.title.lower()), l.price, l.source)
        if sig in dupes:
            continue
        dupes.add(sig)
        v = estate_verdict(l, cfg) if l.source == "EstateSales.net" else evaluate(l, guide, cfg)
        tsig = f"{l.source}|{sig[0]}"
        if not v:
            # Remember the asking price of tracked gear that isn't a deal YET, so that if the
            # seller lowers it (or reposts it cheaper) the alert says PRICE DROP.
            if l.price and l.source != "EstateSales.net" and match(l, guide)[0] is not None:
                rec = {"price": l.price, "t": now_iso}
                old = watch.get(l.key) or watch.get(tsig)
                if old and old["price"] > l.price:
                    rec["was"] = max(old["price"], old.get("was", 0))
                elif old and old.get("was"):
                    rec["was"] = old["was"]
                watch[l.key] = watch[tsig] = rec
            continue
        current.append(v)
        prev = seen.get(l.key)
        e1, e2 = watch.pop(l.key, None), watch.pop(tsig, None)
        earlier = e1 or e2
        was = max([x for x in ((prev or {}).get("price"), (earlier or {}).get("price"),
                               (earlier or {}).get("was")) if x] or [0])
        dropped = l.price is not None and was and l.price <= was - max(drop_min, was * drop_pct)
        if dropped and (prev is None or not prev.get("price") or
                        l.price <= prev["price"] - max(drop_min, prev["price"] * drop_pct)):
            v.reason = f"PRICE DROP ${was:,.0f} → ${l.price:,.0f}. " + v.reason
            new.append(v)
        elif prev is None:
            new.append(v)
        seen[l.key] = {"price": l.price, "tier": v.tier, "title": l.title,
                       "first": (prev or {}).get("first", datetime.now(timezone.utc).isoformat())}

    # Daily "maybes": cheap Craigslist gear from tracked brands with vague titles.
    flagged = {v.listing.key for v in current if v.tier != "CHECK"}
    maybes = state.setdefault("maybes", {})
    for l in listings:
        if l.key not in flagged and l.key not in state.setdefault("maybes_sent", {}) and is_maybe(l, guide, cfg):
            if l.key not in maybes and l.key not in state.setdefault("maybes_black", {}):
                black = photocolor.needs_check(l.title, photocolor.is_receiver(l.title), cfg) and \
                    photocolor.photo_says_black(l.image, log)
                if black and not _any(cfg.get("receiver_face", {}).get("euro_words", []), l.title):
                    state["maybes_black"][l.key] = 1  # black-face receiver: skip, and don't re-check
                    continue
                maybes[l.key] = {"title": l.title, "price": l.price, "url": l.url, "where": l.location}
    send_maybes_digest(cfg, state, args.dry_run)

    # Free photo color check on NEW receiver alerts whose title doesn't say silver/black.
    # Unidentified receivers (CHECK) whose photo looks black are dropped (Ryan wants silver face only).
    # Known 70s guide models just get a warning, since the check is wrong on ~1 in 16 silver photos.
    euro = cfg.get("receiver_face", {}).get("euro_words", [])
    for v in list(new):
        if photocolor.needs_check(v.listing.title, photocolor.is_receiver(v.listing.title, v.entry), cfg) \
                and not _any(euro, v.listing.title) and photocolor.photo_says_black(v.listing.image, log):
            if v.tier == "CHECK":
                new.remove(v)
                current.remove(v)
                continue
            v.cautions = [c for c in v.cautions if not c.startswith("faceplate color")] + \
                ["📷 photo looks BLACK-face, check it's a 70s silver/Euro model"]

    key = lambda v: (v.rank, -(v.est_profit or 0))  # noqa: E731
    current.sort(key=key)
    new.sort(key=key)
    # Keep the state file from growing forever.
    for k in [k for k, r in watch.items() if r["t"] < datetime.fromtimestamp(time.time() - 45 * 86400, timezone.utc).isoformat()]:
        watch.pop(k)
    if len(state.get("maybes_black", {})) > 5000:
        state["maybes_black"] = {}
    if len(seen) > 20000:
        for k in sorted(seen, key=lambda k: seen[k]["first"])[:5000]:
            seen.pop(k)
    state_path.write_text(json.dumps(state, indent=0))
    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    write_report(current, out / "latest.html")
    (out / "latest.json").write_text(json.dumps([{
        "tier": v.tier, "title": v.listing.title, "url": v.listing.url, "price": v.listing.price,
        "source": v.listing.source, "location": v.listing.location, "reason": v.reason,
        "market_low": v.entry.low if v.entry else None, "market_high": v.entry.high if v.entry else None,
        "keeper": v.entry.keeper if v.entry else None, "est_profit": v.est_profit, "cautions": v.cautions,
    } for v in current], indent=1))

    log(f"{len(listings)} listings scanned, {len(current)} flagged, {len(new)} new")
    for v in (current if args.show_all else new):
        print(line(v), end="\n\n")
    if not args.dry_run:
        dispatch(cfg, new, log)
    return new


def main():
    ap = argparse.ArgumentParser(description="Vintage audio deal finder")
    ap.add_argument("--dry-run", action="store_true", help="print finds, send no alerts")
    ap.add_argument("--show-all", action="store_true", help="print every flagged listing, not only new")
    ap.add_argument("--sources", help="comma list, e.g. craigslist,estatesales")
    ap.add_argument("--loop", type=int, metavar="MIN", help="repeat every MIN minutes")
    ap.add_argument("--test-alert", action="store_true", help="send one test push and exit")
    args = ap.parse_args()
    if args.test_alert:
        from .notify import test_alert
        test_alert(yaml.safe_load((ROOT / "config.yaml").read_text()), log)
        return
    while True:
        run_once(args)
        if not args.loop:
            break
        time.sleep(args.loop * 60)


if __name__ == "__main__":
    main()
