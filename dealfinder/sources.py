"""Listing sources. Each returns a list of Listing objects. All are best effort: a failing
source logs a warning and the run continues with the others."""
from __future__ import annotations

import base64
import json
import math
import os
import re
import time

import requests
from bs4 import BeautifulSoup

from .scoring import Listing

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0 Safari/537.36")
S = requests.Session()
S.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})


def miles(lat1, lon1, lat2, lon2):
    r = 3958.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


# ---------------------------------------------------------------- Craigslist
def craigslist(cfg: dict, terms: list[str]) -> list[Listing]:
    """Uses the JSON endpoint the Craigslist site itself calls. Results are newest first and
    already limited to the radius around home."""
    h, sc = cfg["home"], cfg["sources"]["craigslist"]
    out, seen = [], set()
    for q in terms:
        r = S.get("https://sapi.craigslist.org/web/v8/postings/search/full", timeout=25, params={
            "batch": "1-0-360-0-0", "cc": "US", "lang": "en", "query": q, "searchPath": sc["category"],
            "lat": h["lat"], "lon": h["lon"], "search_distance": h["radius_miles"], "sort": "date"})
        r.raise_for_status()
        d = r.json()["data"]
        dec = d["decode"]
        locs, descs = dec.get("locations", []), dec.get("locationDescriptions", [])
        for it in d.get("items", []):
            pid = dec["minPostingId"] + it[0]
            if pid in seen:
                continue
            seen.add(pid)
            price = it[3] if isinstance(it[3], (int, float)) and it[3] >= 0 else None
            tagged = {x[0]: x[1:] for x in it if isinstance(x, list) and x and isinstance(x[0], int)}
            title = it[-1] if isinstance(it[-1], str) else ""
            slug = (tagged.get(6) or [""])[0]
            hid = (tagged.get(13) or [""])[0]
            imgs = tagged.get(4) or []
            img = ""
            if imgs:
                img = "https://images.craigslist.org/" + imgs[0].split(":", 1)[-1] + "_600x450.jpg"
            loc, dist = "", None
            m = re.match(r"(\d+):(\d+)~([-\d.]+)~([-\d.]+)", str(it[4]))
            if m:
                li, di = int(m.group(1)), int(m.group(2))
                if 0 < di < len(descs):
                    loc = str(descs[di])
                dist = miles(h["lat"], h["lon"], float(m.group(3)), float(m.group(4)))
                if dist > h["radius_miles"] + 2:
                    continue
                if dist is not None:
                    loc = f"{loc} ({dist:.0f} mi)".strip()
            url = (f"https://www.craigslist.org/view/d/{slug}/{hid}" if slug and hid
                   else f"https://phoenix.craigslist.org/search/sss?query={requests.utils.quote(title)}")
            out.append(Listing("Craigslist", str(pid), title, url, price, loc, image=img,
                               posted=str(dec.get("minPostedDate", 0) + it[1])))
        time.sleep(1.5)
    return out


# ---------------------------------------------------------------- eBay (official Browse API)
_token = {"v": None, "exp": 0}


def _ebay_token() -> str:
    cid, sec = (os.getenv("EBAY_CLIENT_ID") or "").strip(), (os.getenv("EBAY_CLIENT_SECRET") or "").strip()
    if not (cid and sec):
        raise RuntimeError("EBAY_CLIENT_ID / EBAY_CLIENT_SECRET not set, skipping eBay")
    if _token["v"] and time.time() < _token["exp"] - 60:
        return _token["v"]
    r = requests.post("https://api.ebay.com/identity/v1/oauth2/token", timeout=20,
                      headers={"Authorization": "Basic " + base64.b64encode(f"{cid}:{sec}".encode()).decode(),
                               "Content-Type": "application/x-www-form-urlencoded"},
                      data={"grant_type": "client_credentials", "scope": "https://api.ebay.com/oauth/api_scope"})
    if not r.ok:
        # Safe hints only (never the keys themselves) to help fix setup problems.
        def kind(v):
            return "Production" if "PRD" in v else "Sandbox" if "SBX" in v else "unknown type"
        hint = (f"client id looks {kind(cid)} ({len(cid)} chars); secret looks {kind(sec)} ({len(sec)} chars)"
                + ("; ID and SECRET look SWAPPED" if sec.count("-") > cid.count("-") + 2 or cid.startswith(("PRD-", "SBX-")) else ""))
        raise RuntimeError(f"eBay login failed {r.status_code}: {r.text[:200]} | {hint}")
    j = r.json()
    _token.update(v=j["access_token"], exp=time.time() + j["expires_in"])
    return _token["v"]


def _ebay_search(cfg, q, local: bool, limit=50):
    h = cfg["home"]
    filt = ["buyingOptions:{FIXED_PRICE|BEST_OFFER}", "conditions:{USED|UNSPECIFIED}"]
    if local:
        filt += ["pickupCountry:US", f"pickupPostalCode:{h['zip']}", f"pickupRadius:{h['radius_miles']}",
                 "pickupRadiusUnit:mi", "deliveryOptions:{SELLER_ARRANGED_LOCAL_PICKUP}"]
    r = requests.get("https://api.ebay.com/buy/browse/v1/item_summary/search", timeout=25,
                     headers={"Authorization": f"Bearer {_ebay_token()}",
                              "X-EBAY-C-MARKETPLACE-ID": "EBAY_US",
                              "X-EBAY-C-ENDUSERCTX": f"contextualLocation=country=US,zip={h['zip']}"},
                     params={"q": q, "sort": "newlyListed", "limit": limit, "filter": ",".join(filt)})
    r.raise_for_status()
    return r.json().get("itemSummaries", [])


def ebay(cfg: dict, terms: list[str], local: bool) -> list[Listing]:
    out = []
    for q in terms:
        for it in _ebay_search(cfg, q, local):
            price = float(it.get("price", {}).get("value", 0) or 0) or None
            ship = None
            opts = it.get("shippingOptions") or []
            if not local and opts and "shippingCost" in opts[0]:
                ship = float(opts[0]["shippingCost"]["value"])
            loc = it.get("itemLocation", {})
            if local:
                st, pc = loc.get("stateOrProvince", ""), loc.get("postalCode", "")
                if (st and st.upper() not in ("AZ", "ARIZONA")) or (pc and not pc.startswith(("85", "86"))):
                    continue
            out.append(Listing(
                "eBay local" if local else "eBay", it["itemId"], it.get("title", ""), it.get("itemWebUrl", ""),
                price, ", ".join(x for x in (loc.get("city"), loc.get("stateOrProvince"), loc.get("postalCode")) if x),
                shipping=ship, shipped=not local, image=(it.get("image") or {}).get("imageUrl", ""),
                posted=it.get("itemCreationDate", "")))
        time.sleep(0.5)
    return out


# ---------------------------------------------------------------- EstateSales.net
ES_CITIES = ["Scottsdale", "Phoenix", "Mesa", "Glendale", "Chandler", "Fountain-Hills", "Cave-Creek"]
AUDIO_WORDS = ["stereo", "receiver", "turntable", "record player", "reel to reel", "reel-to-reel",
               "amplifier", "hi-fi", "hifi", "audiophile", "tube amp", "speakers", "cassette deck",
               "tape deck", "console stereo", "stereo console", "vinyl records"]


AMBIGUOUS = {"coral", "yamaha", "advent", "scott", "fisher", "quad", "ess", "infinity", "pioneer", "kenwood",
             "teac", "akai", "technics", "polk", "bose"}


def _es_state(html_text):
    m = re.search(r'<script id="estatesales-net-state"[^>]*>(.*?)</script>', html_text, re.S)
    return json.loads(m.group(1)) if m else {}


def estatesales(cfg: dict, brands: list[str], max_sales=80) -> list[Listing]:
    """Lists upcoming sales around home, then reads each sale's description AND photo captions
    for audio brands / words. Returns one Listing per sale that mentions audio gear."""
    h = cfg["home"]
    sales = {}
    for c in ES_CITIES:
        try:
            r = S.get(f"https://www.estatesales.net/AZ/{c}", timeout=25)
            rows = _es_state(r.text).get("NGRX_STATE", {}).get("ui", {}).get("sales", {}).get("saleRows", {})
            for sid, row in rows.items():
                sales[sid] = row
            for u in re.findall(r'/AZ/[A-Za-z-]+/\d{5}/(\d+)', r.text):
                sales.setdefault(u, {"id": u})
            urls = {sid: u for u, sid in re.findall(r'(/AZ/[A-Za-z-]+/\d{5}/(\d+))', r.text)}
            for sid, u in urls.items():
                sales[sid]["_url"] = u
        except (requests.RequestException, ValueError):
            pass
        time.sleep(1.5)
    out = []
    for sid, row in list(sales.items())[:max_sales]:
        if row.get("latitude") and miles(h["lat"], h["lon"], row["latitude"], row["longitude"]) > h["radius_miles"]:
            continue
        u = row.get("_url")
        if not u:
            continue
        try:
            r = S.get("https://www.estatesales.net" + u, timeout=25)
            r.raise_for_status()
            st = json.dumps(_es_state(r.text))
        except (requests.RequestException, ValueError):
            continue
        texts = [json.loads('"' + x + '"') for x in re.findall(r'"description": "((?:[^"\\]|\\.)*)"', st)]
        texts = list(dict.fromkeys(t.strip() for t in texts if t and t.strip()))
        desc = " | ".join(texts)
        low = desc.lower()
        brand_hits = []
        for b in brands:
            rx = r"(?<![a-z])" + re.escape(b.lower()) + r"(?![a-z])"
            if b.lower() in AMBIGUOUS:
                # "white coral centerpiece" / "Yamaha piano": need an audio word right after it.
                rx += r".{0,40}?(speaker|stereo|receiver|amp|audio|turntable|tuner|cassette|reel)"
            if re.search(rx, low):
                brand_hits.append(b)
        audio_hits = [w for w in AUDIO_WORDS if w in low]
        if brand_hits or audio_hits:
            title = row.get("name") or u
            dates = ""
            if row.get("firstLocalStartDate"):
                dates = str(row["firstLocalStartDate"].get("_value", ""))[:10] if isinstance(row["firstLocalStartDate"], dict) else ""
            city = row.get("cityName") or u.split("/")[2].replace("-", " ")
            img = (row.get("mainPicture") or {}).get("thumbnailUrl", "")
            l = Listing("EstateSales.net", sid, f"Estate sale: {title}", "https://www.estatesales.net" + u, None,
                        f"{city}{' · starts ' + dates if dates else ''}", description=desc, image=img)
            l.brand_hits, l.audio_hits = brand_hits, audio_hits  # type: ignore[attr-defined]
            out.append(l)
        time.sleep(2)
    return out


# ---------------------------------------------------------------- ShopGoodwill (nationwide auctions)
SGW_API = "https://buyerapi.shopgoodwill.com/api/Search/ItemListing"


def shopgoodwill(cfg: dict, terms: list[str], hours_left_max: float = 8) -> list[Listing]:
    """Auctions only become alert-worthy near the end (the current bid is meaningless days out),
    so only auctions ending within `hours_left_max` hours, or Buy Now items, are returned."""
    from datetime import datetime, timedelta, timezone
    out, seen = [], set()
    # ShopGoodwill times are US Pacific; Arizona/Pacific differ by <=1h, close enough here.
    now = datetime.now(timezone.utc) - timedelta(hours=8)
    for q in terms:
        body = {"searchText": q, "selectedCategoryIds": "", "page": 1, "pageSize": 40, "sortColumn": "1",
                "sortDescending": False, "isSize": False, "isWeddingCatagory": "false",
                "isMultipleCategoryIds": False, "isFromHeaderMenuTab": False, "layout": "grid",
                "isFromHomePage": False, "categoryId": 0, "categoryLevel": 0, "categoryLevelNo": "1",
                "closedAuctionDaysBack": "7", "closedAuctionEndingDate": "1/1/0001",
                "highQualityItemsOnly": False, "isFromRecentAuction": False, "lowPrice": "0",
                "highPrice": "999999", "partNumber": "", "useBuyerPrefs": "true", "searchUSAOnly": "true",
                "searchBuyNowOnly": "", "searchNoPicturesItems": "", "searchCanadaOnly": "false",
                "searchOfficeOnly": "", "savedSearchId": 0, "selectedGroup": "", "selectedSellerIds": "",
                "searchDescriptions": "false", "showOnlyFavoriteSeller": False, "catIds": ""}
        r = S.post(SGW_API, json=body, timeout=25, headers={"Origin": "https://shopgoodwill.com",
                                                              "Referer": "https://shopgoodwill.com/"})
        r.raise_for_status()
        for it in (r.json().get("searchResults") or {}).get("items") or []:
            iid = str(it.get("itemId"))
            title = (it.get("title") or "").strip()
            if iid in seen or re.search(r"\bpick[\s-]?up\b|local pickup", title, re.I):
                continue  # pickup-only lots could be anywhere in the US
            seen.add(iid)
            buy_now = float(it.get("buyNowPrice") or 0)
            bid = float(it.get("currentPrice") or 0)
            try:
                end = datetime.fromisoformat(it["endTime"]).replace(tzinfo=timezone.utc)
                hours = (end - now).total_seconds() / 3600
            except (KeyError, ValueError):
                hours = 999
            if not buy_now and not (0 < hours <= hours_left_max):
                continue
            price = buy_now or bid
            note = (f"Buy Now" if buy_now else
                    f"auction, {it.get('numBids', 0)} bids, ends in {hours:.0f}h — expect the final price higher")
            img = (it.get("imageURL") or "").replace("\\", "/")
            l = Listing("ShopGoodwill", iid, title, f"https://shopgoodwill.com/item/{iid}", price, note,
                        shipped=True, image=img, posted=it.get("startTime", ""))
            out.append(l)
        time.sleep(1)
    return out
