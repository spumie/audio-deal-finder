"""Facebook Marketplace alerts forwarded from your Android phone.

A free automation app on the phone (MacroDroid) catches each Facebook notification and posts
its text to a private ntfy "inbox" topic. Each scan reads new messages from that topic,
pulls out the item title and price, and scores them like any other listing.

Secret: NTFY_INBOX_TOPIC (a second, different random topic name; not your alerts topic).
"""
from __future__ import annotations

import json
import os
import re
from urllib.parse import quote

import requests

from .scoring import Listing

PRICE_RE = re.compile(r"(?:US)?\$\s?([\d,]+(?:\.\d\d)?)|\bFree\b", re.I)
ITEM_RE = re.compile(r"marketplace/item/(\d{6,})")
NOISE = re.compile(r"(new listings? (for|in|matching)|matches your (saved )?search|marketplace|"
                   r"saved search|you might like|check out|is now|for sale|just listed|near you)[:\-–·]?",
                   re.I)


def parse_notification(text: str):
    """Best-effort: 'New listing for "marantz": Marantz 2270 receiver · $450' -> (title, price)."""
    m = PRICE_RE.search(text)
    price = None if not m else (0.0 if m.group(0).lower() == "free" else float(m.group(1).replace(",", "")))
    t = PRICE_RE.sub(" ", text)
    t = re.sub(r"[\"“”']([^\"“”']{1,40})[\"“”']\s*:", " ", t)  # drop the 'for "marantz":' search label
    t = NOISE.sub(" ", t)
    t = re.sub(r"\s*[·|•]\s*", " ", t)
    t = re.sub(r"\s{2,}", " ", t).strip(" -–:·,.")
    return t, price


def phone_inbox(cfg: dict, state: dict) -> list[Listing]:
    topic = (os.getenv("NTFY_INBOX_TOPIC") or "").strip()
    if not topic:
        raise RuntimeError("NTFY_INBOX_TOPIC not set, skipping forwarded phone alerts")
    since = state.get("inbox_since", "24h")
    r = requests.get(f"https://ntfy.sh/{quote(topic)}/json", params={"poll": "1", "since": since}, timeout=20)
    r.raise_for_status()
    out = []
    for line in r.text.splitlines():
        try:
            m = json.loads(line)
        except ValueError:
            continue
        if m.get("event") != "message":
            continue
        state["inbox_since"] = m["id"]
        raw = " ".join(x for x in (m.get("title", ""), m.get("message", "")) if x)
        title, price = parse_notification(raw)
        # The phone may forward every Facebook notification. Anything without a price is not a
        # Marketplace listing (e.g. personal messages), so drop it without logging it.
        if not title or price is None:
            continue
        iid = ITEM_RE.search(raw)
        url = (f"https://www.facebook.com/marketplace/item/{iid.group(1)}/" if iid else
               f"https://www.facebook.com/marketplace/phoenix/search?query={quote(title[:60])}")
        out.append(Listing("FB Marketplace", iid.group(1) if iid else m["id"], title, url, price,
                           "forwarded from your phone"))
    return out
