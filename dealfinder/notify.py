"""Send alerts: ntfy push, Discord, email. Each channel is optional (configured by env vars)."""
from __future__ import annotations

import html
import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import requests

from .scoring import TIER_EMOJI, TIER_ORDER, Verdict


def stars(n: int) -> str:
    return "★" * round(n / 2) + "☆" * (5 - round(n / 2))


def line(v: Verdict) -> str:
    l, e = v.listing, v.entry
    price = "estate sale" if l.price is None else ("FREE" if l.price == 0 else f"${l.price:,.0f}")
    if l.shipped:
        price += f" + ~${(v.total_cost or 0) - (l.price or 0):,.0f} ship"
    head = f"{TIER_EMOJI[v.tier]} {v.tier}: {l.title} ({price})"
    parts = [head]
    if e:
        flip = (f"flip profit ~${v.est_profit:,.0f}" if v.est_profit is not None and v.est_profit > 0
                else "no flip margin (keeper buy)")
        parts.append(f"Market ${e.low:,.0f}-{e.high:,.0f} · {flip} · keeper {stars(e.keeper)} ({e.keeper}/10)")
    parts.append(f"{v.reason} · {l.source}{' · ' + l.location if l.location else ''}")
    if v.cautions:
        parts.append("⚠️ " + ", ".join(v.cautions))
    parts.append(l.url)
    return "\n".join(parts)


def send_ntfy(topic: str, v: Verdict):
    l = v.listing
    msg = {
        "topic": topic,
        "title": f"{TIER_EMOJI[v.tier]} {v.tier}: {l.title}"[:250],
        "message": line(v).split("\n", 1)[1],
        "click": l.url,
        "priority": {"STEAL": 5, "RARE": 4, "DEAL": 4, "KEEPER": 3, "CHECK": 2}[v.tier],
    }
    if l.image:
        msg["attach"] = l.image
    requests.post("https://ntfy.sh/", json=msg, timeout=15).raise_for_status()


def send_discord(url: str, verdicts: list[Verdict]):
    for i in range(0, len(verdicts), 10):
        embeds = []
        for v in verdicts[i:i + 10]:
            l = v.listing
            emb = {"title": f"{TIER_EMOJI[v.tier]} {v.tier}: {l.title}"[:250], "url": l.url,
                   "description": line(v).split("\n", 1)[1][:2000]}
            if l.image:
                emb["thumbnail"] = {"url": l.image}
            embeds.append(emb)
        requests.post(url, json={"embeds": embeds}, timeout=15)


def send_email(cfg: dict, subject: str, verdicts: list[Verdict]):
    ec = cfg["notify"]["email"]
    to, user, pw = (os.getenv(ec[k]) for k in ("to_env", "user_env", "password_env"))
    if not (to and user and pw):
        return False
    rows = []
    for v in verdicts:
        l, e = v.listing, v.entry
        img = f'<img src="{html.escape(l.image)}" width="120" style="float:left;margin-right:10px">' if l.image else ""
        detail = html.escape(line(v)).replace("\n", "<br>")
        rows.append(f'<div style="overflow:hidden;border-bottom:1px solid #ddd;padding:8px">{img}'
                    f'<a href="{html.escape(l.url)}">{detail}</a></div>')
    msg = MIMEMultipart("alternative")
    msg["Subject"], msg["From"], msg["To"] = subject, user, to
    msg.attach(MIMEText("\n\n".join(line(v) for v in verdicts), "plain", "utf-8"))
    msg.attach(MIMEText("".join(rows), "html", "utf-8"))
    with smtplib.SMTP(ec["smtp_host"], ec["smtp_port"], timeout=30) as s:
        s.starttls()
        s.login(user, pw)
        s.sendmail(user, [t.strip() for t in to.split(",")], msg.as_string())
    return True


def dispatch(cfg: dict, verdicts: list[Verdict], log=print):
    """Instant alerts for top tiers; everything (incl. CHECK) goes in the email digest."""
    if not verdicts:
        return
    n = cfg["notify"]
    cutoff = TIER_ORDER.index(n.get("instant_min_tier", "KEEPER"))
    instant = [v for v in verdicts if v.rank <= cutoff]
    cap = n.get("max_instant_per_run", 6)
    overflow = instant[cap:]
    instant = instant[:cap]
    topic = (os.getenv(n["ntfy_topic_env"]) or "").strip()
    if not topic:
        log("ntfy: NTFY_TOPIC secret is missing or empty, no phone alerts sent")
    else:
        log(f"ntfy: sending {len(instant)} alert(s) to topic {topic[:3]}…{topic[-2:]} ({len(topic)} chars)")
        for v in instant:
            try:
                send_ntfy(topic, v)
            except Exception as ex:  # noqa: BLE001
                log(f"ntfy failed: {ex}")
        if overflow:
            try:
                requests.post("https://ntfy.sh/", timeout=15, json={
                    "topic": topic, "priority": 3,
                    "title": f"+{len(overflow)} more audio finds this scan",
                    "message": "\n".join(f"{TIER_EMOJI[v.tier]} {v.listing.title[:60]}" for v in overflow[:15])})
            except Exception as ex:  # noqa: BLE001
                log(f"ntfy failed: {ex}")
    hook = os.getenv(n["discord_webhook_env"])
    if hook:
        try:
            send_discord(hook, verdicts)
        except Exception as ex:  # noqa: BLE001
            log(f"discord failed: {ex}")
    try:
        top = verdicts[0]
        subj = f"{len(verdicts)} audio finds · top: {top.tier} {top.listing.title[:60]}"
        send_email(cfg, subj, verdicts)
    except Exception as ex:  # noqa: BLE001
        log(f"email failed: {ex}")


def test_alert(cfg: dict, log=print):
    topic = (os.getenv(cfg["notify"]["ntfy_topic_env"]) or "").strip()
    if not topic:
        log("TEST: NTFY_TOPIC secret is missing or empty. Check the secret name is exactly NTFY_TOPIC.")
        return
    log(f"TEST: topic starts '{topic[:3]}', ends '{topic[-2:]}', {len(topic)} characters")
    r = requests.post("https://ntfy.sh/", json={"topic": topic, "title": "🎧 Test alert from your deal finder",
                                                 "message": "If you can read this, phone alerts work.",
                                                 "priority": 4}, timeout=15)
    log(f"TEST: ntfy answered {r.status_code} {r.text[:200]}")
