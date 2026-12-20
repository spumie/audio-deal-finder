"""Read Facebook Marketplace alert emails from Gmail and turn them into listings.

Nothing logs into Facebook. The scanner reads your Gmail (read-only, via an App Password),
finds recent emails from Facebook that link to Marketplace items, and pulls out each item's
title and price so it can be scored like any other listing.

Secrets: GMAIL_ADDRESS, GMAIL_APP_PASSWORD (Google Account -> Security -> App passwords).
"""
from __future__ import annotations

import email
import imaplib
import os
import re
from email.header import decode_header, make_header
from urllib.parse import unquote

from bs4 import BeautifulSoup

from .scoring import Listing

ITEM_RE = re.compile(r"marketplace/item/(\d{6,})")
PRICE_RE = re.compile(r"(?:US)?\$\s?([\d,]+(?:\.\d\d)?)|\bFree\b", re.I)
JUNK = re.compile(r"^(view|see|open|shop|browse|more|listing|marketplace|facebook|unsubscribe|"
                  r"new listings?|a new listing|this message|you'?re receiving|matches your|·|\W+)", re.I)


def _price(text: str):
    m = PRICE_RE.search(text)
    if not m:
        return None
    return 0.0 if m.group(0).lower() == "free" else float(m.group(1).replace(",", ""))


def _item_id(href: str):
    for _ in range(3):  # FB wraps links in redirects, sometimes URL-encoded twice
        m = ITEM_RE.search(href)
        if m:
            return m.group(1)
        href = unquote(href)
    return None


def parse_email_html(html: str, subject: str = "") -> list[tuple[str, str, float | None]]:
    """Return (item_id, title, price) for each Marketplace item linked in the email."""
    soup = BeautifulSoup(html, "html.parser")
    found: dict[str, tuple[str, float | None]] = {}
    for a in soup.find_all("a", href=True):
        iid = _item_id(a["href"])
        if not iid:
            continue
        # Walk up until the block holds a price, but stop before it swallows other items.
        node, block = a, a
        for _ in range(6):
            if node.parent is None:
                break
            node = node.parent
            ids = {_item_id(x["href"]) for x in node.find_all("a", href=True)} - {None}
            if len(ids) > 1:
                break
            block = node
            if PRICE_RE.search(block.get_text(" ")):
                break
        lines = [l.strip() for l in block.get_text("\n").split("\n") if l.strip()]
        price = next((p for p in (_price(l) for l in lines) if p is not None), None)
        words = [l for l in lines if not PRICE_RE.fullmatch(l) and not JUNK.match(l) and len(l) > 3]
        title = max(words, key=len) if words else ""
        old = found.get(iid)
        if not old or (not old[0] and title) or (old[1] is None and price is not None):
            found[iid] = (title or (old[0] if old else ""), price if price is not None else (old[1] if old else None))
    # Single-item emails often carry the title and price in the subject.
    if len(found) == 1:
        iid, (t, p) = next(iter(found.items()))
        sp = _price(subject)
        if sp is not None:  # the subject names the item, e.g. "Sansui 9090DB receiver · $800"
            st = re.sub(r"\s*[·\-|:]?\s*(US)?\$[\d,]+.*$", "", subject).strip()
            found[iid] = (st or t, p if p is not None else sp)
    return [(i, t, p) for i, (t, p) in found.items()]


def fb_email(cfg: dict, days: int = 2) -> list[Listing]:
    user, pw = os.getenv("GMAIL_ADDRESS"), (os.getenv("GMAIL_APP_PASSWORD") or "").replace(" ", "")
    if not (user and pw):
        raise RuntimeError("GMAIL_ADDRESS / GMAIL_APP_PASSWORD not set, skipping Facebook emails")
    out, seen = [], set()
    with imaplib.IMAP4_SSL("imap.gmail.com") as M:
        M.login(user, pw)
        # All Mail, read-only, so emails in Promotions/Updates are found and nothing is marked read.
        M.select('"[Gmail]/All Mail"', readonly=True)
        q = f'from:(facebookmail.com OR facebook.com) newer_than:{days}d marketplace'
        typ, data = M.search(None, "X-GM-RAW", f'"{q}"')
        ids = data[0].split()[-60:] if typ == "OK" and data and data[0] else []
        for num in ids:
            typ, msg_data = M.fetch(num, "(BODY.PEEK[])")
            if typ != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                continue
            msg = email.message_from_bytes(msg_data[0][1])
            subject = str(make_header(decode_header(msg.get("Subject", ""))))
            html = ""
            for part in msg.walk():
                if part.get_content_type() == "text/html":
                    html = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
                    break
            if not html:
                continue
            for iid, title, price in parse_email_html(html, subject):
                if iid in seen or not title:
                    continue
                seen.add(iid)
                out.append(Listing("FB Marketplace", iid, title,
                                   f"https://www.facebook.com/marketplace/item/{iid}/", price,
                                   "from your FB alert email"))
    return out
