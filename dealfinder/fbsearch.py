"""Facebook Marketplace searches through ScrapeCreators, a paid search API.

The service searches the public (logged-out) Marketplace pages, so no Facebook account is used.
Each search costs 1 credit and returns up to about 24 listings. Listings include the time they were
posted; in the Dec 2026 trial the newest results were about 15 minutes old.

Secret: SCRAPECREATORS_API_KEY.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import requests

from .scoring import Listing

API = "https://api.scrapecreators.com/v1/facebook/marketplace/search"


class OutOfCredits(RuntimeError):
    pass


def _price(p: dict | None):
    try:
        return float((p or {}).get("amount"))
    except (TypeError, ValueError):
        return None


def parse(data: dict, states: list[str], exclude_cities: list[str] = ()) -> list[Listing]:
    out, far = [], {c.lower() for c in exclude_cities}
    for it in data.get("listings") or []:
        loc = it.get("location") or {}
        if not it.get("id") or not it.get("title") or it.get("is_sold") or it.get("is_pending"):
            continue
        # Facebook treats the radius as a hint, so drop listings from other states.
        if states and loc.get("state") and loc["state"] not in states:
            continue
        if (loc.get("city") or "").lower() in far:
            continue
        out.append(Listing("FB Marketplace", str(it["id"]), it["title"],
                           f"https://www.facebook.com/marketplace/item/{it['id']}/", _price(it.get("price")),
                           ", ".join(x for x in (loc.get("city"), loc.get("state")) if x),
                           image=(it.get("primary_photo") or {}).get("url") or "",
                           posted=it.get("creation_time") or ""))
    return out


def in_hours(hours: list[int], now: datetime | None = None) -> bool:
    now = now or datetime.now(timezone(timedelta(hours=-7)))  # Arizona has no daylight saving time
    return hours[0] <= now.hour < hours[1]


def _warn_out_of_credits(cfg: dict):
    topic = (os.getenv(cfg["notify"]["ntfy_topic_env"]) or "").strip()
    if topic:
        requests.post("https://ntfy.sh/", timeout=15, json={
            "topic": topic, "priority": 4, "title": "Facebook search is paused",
            "message": "The ScrapeCreators credits ran out, so the scanner can't check Facebook "
                       "Marketplace until you add more.",
            "click": "https://scrapecreators.com/pricing"}).raise_for_status()


def fb_search(cfg: dict, state: dict, log, dry_run: bool = False) -> list[Listing]:
    key = (os.getenv("SCRAPECREATORS_API_KEY") or "").strip()
    if not key:
        raise RuntimeError("SCRAPECREATORS_API_KEY not set, skipping Facebook search")
    sc, home = cfg["sources"]["fb_search"], cfg["home"]
    searches = [(q, "suggested", "last_7_days") for q in sc["terms"]] + \
               [(q, "creation_time_descend", "last_24_hours") for q in sc.get("newest_terms", [])]
    found: dict[str, Listing] = {}
    errors, left = [], None
    try:
        for q, sort, listed in searches:
            try:
                r = requests.get(API, headers={"x-api-key": key}, timeout=40, params={
                    "query": q, "lat": home["lat"], "lng": home["lon"],
                    "radius_km": round(sc["radius_miles"] * 1.609), "sort_by": sort,
                    "date_listed": listed, "delivery_method": "local_pickup",
                    "availability": "available"})
                if r.status_code == 402:
                    raise OutOfCredits("ScrapeCreators is out of credits")
                r.raise_for_status()
                data = r.json()
            except (requests.RequestException, ValueError) as ex:
                errors.append(f"{q}: {ex}")
                continue
            left = data.get("credits_remaining", left)
            for l in parse(data, sc.get("states", []), sc.get("exclude_cities", [])):
                found.setdefault(l.id, l)
    except OutOfCredits:
        # Send one push, so Facebook never goes quiet without a reason.
        if not state.get("fb_credits_warned") and not dry_run:
            _warn_out_of_credits(cfg)
            state["fb_credits_warned"] = True
        if not found:
            raise
    else:
        if len(errors) < len(searches):
            state.pop("fb_credits_warned", None)
    if errors:
        log(f"fb_search: {len(errors)} of {len(searches)} searches failed, first: {errors[0]}")
        if len(errors) == len(searches):
            raise RuntimeError("every Facebook search failed")
    if left is not None:
        log(f"fb_search: {left} credits left")
    return list(found.values())
