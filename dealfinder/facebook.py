"""OPTIONAL Facebook Marketplace scanner. Runs ONLY on your own computer with your own logged-in
browser session (adapted from your older audio_hunter tool). It cannot run in the cloud.

Heads up: Facebook's terms prohibit automated access. Keep it gentle (the default is a few
searches every 30+ minutes). Facebook may still challenge or restrict the account.
Setup once:  pip install playwright && playwright install chromium
             python -m dealfinder.facebook --login     (log in in the window that opens)
Then set sources.facebook.enabled: true in config.yaml.
"""
from __future__ import annotations

import argparse
import re
import time
from pathlib import Path

from .scoring import Listing

SESSION_DIR = Path(__file__).resolve().parent.parent / "fb_session"
URL = "https://www.facebook.com/marketplace/phoenix/search?query={q}&exact=false&radius={r}&sortBy=creation_time_descend"


def _ctx(p, headless=True):
    SESSION_DIR.mkdir(exist_ok=True)
    return p.chromium.launch_persistent_context(
        str(SESSION_DIR), headless=headless, viewport={"width": 1280, "height": 900}, locale="en-US",
        timezone_id="America/Phoenix", args=["--disable-blink-features=AutomationControlled"],
        ignore_default_args=["--enable-automation"])


def login():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        c = _ctx(p, headless=False)
        c.new_page().goto("https://www.facebook.com/login/")
        input("Log in to Facebook in the browser window, then press Enter here... ")
        c.close()


def _price(t):
    if "free" in t.lower():
        return 0.0
    m = re.search(r"\$\s?([\d,]+)", t)
    return float(m.group(1).replace(",", "")) if m else None


def facebook(cfg: dict, terms: list[str]) -> list[Listing]:
    if not SESSION_DIR.exists():
        raise RuntimeError("No Facebook session. Run: python -m dealfinder.facebook --login")
    from playwright.sync_api import sync_playwright
    out, seen = [], set()
    radius = cfg["home"]["radius_miles"]
    with sync_playwright() as p:
        c = _ctx(p)
        page = c.new_page()
        for q in terms:
            page.goto(URL.format(q=q.replace(" ", "%20"), r=radius), timeout=30000, wait_until="domcontentloaded")
            page.wait_for_timeout(4000)
            if "login" in page.url:
                c.close()
                raise RuntimeError("Facebook session expired. Run: python -m dealfinder.facebook --login")
            for _ in range(2):
                page.mouse.wheel(0, 2500)
                page.wait_for_timeout(1500)
            for a in page.query_selector_all('a[href*="/marketplace/item/"]')[:30]:
                href = (a.get_attribute("href") or "").split("?")[0]
                m = re.search(r"/marketplace/item/(\d+)", href)
                if not m or m.group(1) in seen:
                    continue
                seen.add(m.group(1))
                lines = [x.strip() for x in (a.inner_text() or "").splitlines() if x.strip()]
                price_line = next((x for x in lines if x.startswith("$") or x.lower() == "free"), "")
                rest = [x for x in lines if x != price_line and not x.startswith("$")]
                title = rest[0] if rest else ""
                loc = rest[1] if len(rest) > 1 else ""
                img = a.query_selector("img")
                if title:
                    out.append(Listing("FB Marketplace", m.group(1), title,
                                       f"https://www.facebook.com/marketplace/item/{m.group(1)}/",
                                       _price(price_line), loc, image=img.get_attribute("src") if img else ""))
            time.sleep(4)
        c.close()
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--login", action="store_true")
    if ap.parse_args().login:
        login()
