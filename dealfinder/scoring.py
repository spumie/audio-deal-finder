"""Match listings against the price guide and decide whether they deserve an alert."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

TIER_ORDER = ["STEAL", "RARE", "DEAL", "KEEPER", "CHECK"]
TIER_EMOJI = {"STEAL": "🔥", "RARE": "💎", "DEAL": "💰", "KEEPER": "🎧", "CHECK": "👀"}


@dataclass
class Listing:
    source: str
    id: str
    title: str
    url: str
    price: Optional[float]
    location: str = ""
    description: str = ""
    shipping: Optional[float] = None   # None = local pickup or unknown
    shipped: bool = False              # True = item would have to be shipped to you
    image: str = ""
    posted: str = ""

    @property
    def key(self) -> str:
        return f"{self.source}:{self.id}"

    @property
    def text(self) -> str:
        return f"{self.title} {self.description}"


@dataclass
class GuideEntry:
    brand: str
    models: list
    type: str
    low: float
    high: float
    keeper: int = 5
    rare: bool = False
    bulky: bool = False
    aliases: list = field(default_factory=list)
    years: list = field(default_factory=lambda: [1900, 2100])
    _brand_re: re.Pattern = None
    _model_res: list = None

    @property
    def mid(self) -> float:
        return (self.low + self.high) / 2


@dataclass
class Verdict:
    tier: str
    listing: Listing
    entry: Optional[GuideEntry]
    matched_model: str = ""
    total_cost: Optional[float] = None
    ratio: Optional[float] = None
    est_profit: Optional[float] = None
    cautions: list = field(default_factory=list)
    reason: str = ""

    @property
    def rank(self) -> int:
        return TIER_ORDER.index(self.tier)


def _word(s: str) -> str:
    return r"(?<![A-Za-z0-9])" + re.escape(s) + r"(?![A-Za-z0-9])"


def model_regex(model: str) -> re.Pattern:
    """'SX-1250' -> matches SX-1250, SX1250, SX 1250, sx.1250 (and SX-1250B) but not SX-12500,
    $1250, or "7 channel" for model "7C"."""
    prefix_only = model.endswith("-")
    tokens = re.findall(r"[A-Za-z]+|\d+|[^A-Za-z\d]+", model.rstrip("-"))
    body, prev = "", None
    for t in tokens:
        if not t[0].isalnum():
            body += r"[\s\-\.]?"
            prev = "sep"
            continue
        kind = "a" if t[0].isalpha() else "d"
        # A separator may appear between letter/digit runs ("SX 1250", "CS-63 DX"). The tail
        # check below stops "7C" from matching "7 channel".
        if prev in ("a", "d") and prev != kind:
            body += r"[\s\-\.]?"
        body += re.escape(t)
        prev = kind
    if prefix_only:
        body += r"[\s\-]?\d{2,}"
        tail = r"(?![0-9])"
    else:
        tail = r"(?![0-9])" if prev == "d" else r"(?![A-Za-z0-9])"
    # Don't let a bare number match a price like "$2500" or "2,500".
    return re.compile(r"(?<![A-Za-z0-9\$,])" + body + tail, re.I)


def load_guide(raw: list) -> list[GuideEntry]:
    entries = []
    for r in raw:
        e = GuideEntry(**r)
        names = [e.brand] + list(e.aliases or [])
        e._brand_re = re.compile("|".join(_word(n) for n in names), re.I)
        plain, overrides = [], {}
        for m in e.models:
            mm = re.match(r"^(.*?)\s*=\s*(\d+)\s*-\s*(\d+)$", str(m))
            if mm:
                overrides[mm.group(1)] = (float(mm.group(2)), float(mm.group(3)))
                plain.append(mm.group(1))
            else:
                plain.append(str(m))
        if overrides:
            # Split into one entry per priced model so each gets its own range.
            for m in plain:
                lo, hi = overrides.get(m, (e.low, e.high))
                sub = GuideEntry(**{**r, "models": [m], "low": lo, "high": hi})
                sub._brand_re = re.compile("|".join(_word(n) for n in names), re.I)
                sub._model_res = [(m, model_regex(m))]
                entries.append(sub)
            continue
        e._model_res = [(m, model_regex(m)) for m in plain]
        entries.append(e)
    # Longer (more specific) model names first, so "NS-1000M" beats "NS-1000".
    return entries


def match(listing: Listing, guide: list[GuideEntry]) -> tuple[Optional[GuideEntry], str]:
    best, best_model = None, ""
    title_text = listing.title
    full_text = listing.text
    for e in guide:
        if not e._brand_re.search(full_text):
            continue
        for m, rx in e._model_res:
            # Model must be in the title (descriptions mention other gear too often).
            hit = rx.search(title_text)
            if hit and len(m) > len(best_model):
                best, best_model = e, m
    return best, best_model


def in_era(entry: GuideEntry, cfg: dict) -> bool:
    lo, hi = cfg.get("era", [1900, 2100])
    a, b = entry.years
    return a <= hi and b >= lo


_YEAR = re.compile(r"(?<!\d)(19[5-9]\d|20[0-2]\d)(?!\d)|(?<![\d'])'?([5-9]0)'?s(?![a-z])", re.I)


def wrong_era(title: str, cfg: dict) -> bool:
    """True if the title names a year or decade, and none of them falls inside the era."""
    lo, hi = cfg.get("era", [1900, 2100])
    years = []
    for full, dec in _YEAR.findall(title):
        if full:
            years.append((int(full), int(full)))
        elif dec:
            d = 1900 + int(dec)
            years.append((d, d + 9))
    return bool(years) and not any(a <= hi and b >= lo for a, b in years)


def _any(words, text):
    """Whole-word match. Patterns starting with 're:' are regexes."""
    out = []
    for w in words:
        w = str(w)
        if w.startswith("re:"):
            if re.search(w[3:], text, re.I):
                out.append(w)
        elif re.search(r"(?<![a-z0-9])" + re.escape(w.lower().strip()) + r"(?![a-z0-9])", text.lower()):
            out.append(w)
    return out


def evaluate(listing: Listing, guide: list[GuideEntry], cfg: dict) -> Optional[Verdict]:
    a = cfg["alerts"]
    text = listing.text
    if _any(cfg.get("exclude_words", []), listing.title):
        return None
    if _any(cfg.get("modern_words", []), listing.title):
        return None
    # Later (post-70s) model numbers/features are never wanted, even when a guide model also matches.
    if _any(cfg.get("later_model_patterns", []), listing.title):
        return None
    cautions = _any(cfg.get("caution_words", []), text)

    entry, model = match(listing, guide)
    # "Technics SL-1200 with dust cover" is a turntable, not a cover: only look before with/w/+/&.
    head = re.split(r"\s(?:with|w/|w\.|includes?|including|plus|\+|&(?!\s*repair))\s", listing.title, maxsplit=1, flags=re.I)[0]
    is_part = bool(_any(cfg.get("part_words", []), head))
    if is_part:
        entry, model = None, ""
    if entry is not None and not in_era(entry, cfg):
        return None
    is_rcv = (entry is not None and entry.type == "receiver") or bool(re.search(r"\breceivers?\b", listing.title, re.I))
    keep, face_note = face_check(listing, is_rcv, cfg, known_model=entry is not None)
    if not keep:
        return None
    if face_note:
        cautions = cautions + [face_note]
    price = listing.price
    if price is None or price <= 0:
        # Free or no price: interesting only if it names known gear.
        if entry and price == 0:
            return Verdict("STEAL", listing, entry, model, 0, 0, entry.mid, cautions, "Free!")
        return None

    if entry is None:
        # Unknown model: trust a year/decade in the title, and want a vintage-ish hint.
        if is_part or wrong_era(listing.title, cfg) or _any(cfg.get("later_model_patterns", []), listing.title):
            return None
        brands = cfg.get("priority_brands", [])
        hit = [b for b in brands if re.search(_word(b), listing.title, re.I)]
        vintage = _any(cfg.get("vintage_words", []), text)
        if hit and vintage and price <= a["cheap_priority_max"] and not listing.shipped:
            return Verdict("CHECK", listing, None, "", price, None, None, cautions,
                           f"Cheap {hit[0]}, model not in price guide")
        return None

    broken = _any(cfg.get("broken_words", []), listing.title)
    if broken:
        # Non-working units are worth roughly a third of a working one; no keeper/rare framing.
        from dataclasses import replace
        f = a.get("broken_value_pct", 35) / 100
        entry = replace(entry, low=entry.low * f, high=entry.high * f, keeper=0, rare=False)
    floor_pct = a.get("min_price_pct_of_low", 15)
    if listing.source.startswith("eBay"):
        floor_pct = max(floor_pct, a.get("ebay_min_price_pct_of_low", {}).get(entry.type, 0))
    if price < entry.low * floor_pct / 100:
        if listing.source != "Craigslist":
            return None
        return Verdict("CHECK", listing, entry, model, price, price / entry.mid, None, cautions,
                       f"Suspiciously cheap for a {entry.brand} {model}: could be a steal, or parts/accessory")
    ship = listing.shipping
    if listing.shipped and ship is None:
        ship = a["ship_estimate"]["bulky" if entry.bulky else "normal"]
    ship = ship or 0
    if listing.shipped and ship > a["max_ship_cost"]:
        return None
    total = price + ship
    ratio = total / entry.mid
    # Resale value: if you flip locally there are no fees. Use the guide low as a safe sell price.
    sell = entry.low if not listing.shipped else entry.low * (1 - a["resale_fee_pct"] / 100)
    profit = sell - total

    tier, reason = None, ""
    if ratio <= a["steal_ratio"] and profit >= a["min_profit"]:
        tier, reason = "STEAL", f"{ratio:.0%} of typical price"
    elif entry.rare and ratio <= a["rare_max_ratio"]:
        tier, reason = "RARE", f"Rarely seen, priced at {ratio:.0%} of typical"
    elif ratio <= a["deal_ratio"] and profit >= a["min_profit"]:
        tier, reason = "DEAL", f"{ratio:.0%} of typical price"
    elif entry.keeper >= a["keeper_min_score"] and ratio <= a["keeper_max_ratio"]:
        tier, reason = "KEEPER", f"Keeper-grade gear at {ratio:.0%} of typical"
    if tier is None:
        return None
    # Shipped items only earn instant attention if they're exceptional.
    if listing.shipped and tier == "DEAL" and entry.keeper < 7:
        return None
    return Verdict(tier, listing, entry, model, total, ratio, profit, cautions, reason)


def face_check(listing: Listing, is_receiver: bool, cfg: dict, known_model: bool = False):
    """Receivers must be silver face, except European versions of US silver-face models.
    Returns (keep, caution) where caution is a note for the alert or None."""
    f = cfg.get("receiver_face", {})
    if not f.get("enabled") or not is_receiver:
        return True, None
    t = listing.title
    if _any(f.get("silver_words", []), t):
        return True, None
    if _any(f.get("black_words", []), t):
        if _any(f.get("euro_words", []), t):
            return True, "European black-face version"
        return False, None
    # 70s receivers in the price guide were sold silver in the US; only flag unknown models.
    return True, (None if known_model else "faceplate color not stated, check photos")


def is_maybe(listing: Listing, guide: list[GuideEntry], cfg: dict) -> bool:
    """Cheap Craigslist receiver/amp/speaker from a tracked brand, even with a vague title.
    These go in one daily digest instead of instant pings."""
    d = cfg.get("daily_maybes", {})
    if not d.get("enabled") or listing.source not in d.get("sources", ["Craigslist"]):
        return False
    if listing.price is None or listing.price > d.get("max_price", 150):
        return False
    t = listing.title
    for key in ("exclude_words", "modern_words", "part_words", "later_model_patterns"):
        if _any(cfg.get(key, []), t):
            return False
    if wrong_era(t, cfg):
        return False
    entry, _ = match(listing, guide)
    if entry is not None and not in_era(entry, cfg):
        return False
    brands = cfg.get("priority_brands", []) + cfg.get("watch_brands", [])
    if not any(re.search(_word(b), t, re.I) for b in brands):
        return False
    if not _any(d.get("kinds", []), t):
        return False
    # 1970s only: an in-era guide model, or a 70s hint in the title.
    if entry is None and not _any(cfg.get("vintage_words", []), listing.text):
        return False
    keep, _ = face_check(listing, bool(re.search(r"\breceivers?\b", t, re.I)) or
                         (entry is not None and entry.type == "receiver"), cfg)
    return keep
