"""Temporary: one round of real Facebook searches plus listing times. Removed after the trial."""
import json, os, sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import requests, yaml
cfg = yaml.safe_load(open("config.yaml"))
sc, h = cfg["sources"]["fb_search"], cfg["home"]
H = {"x-api-key": os.environ["SCRAPECREATORS_API_KEY"].strip()}
B = "https://api.scrapecreators.com/v1/facebook/marketplace/"
def search(q):
    r = requests.get(B + "search", headers=H, timeout=60, params={
        "query": q, "lat": h["lat"], "lng": h["lon"], "radius_km": round(sc["radius_miles"] * 1.609),
        "sort_by": "creation_time_descend", "date_listed": "last_24_hours",
        "delivery_method": "local_pickup", "availability": "available"})
    if r.status_code != 200:
        print("SEARCHFAIL", q, r.status_code, r.text[:200]); return q, {}
    return q, r.json()
def item(i):
    r = requests.get(B + "item/", headers=H, timeout=60, params={"id": i})
    return (i, r.json().get("creation_time")) if r.status_code == 200 else (i, f"HTTP {r.status_code}")
print("NOW", datetime.now(timezone.utc).isoformat())
first, sample = {}, []
with ThreadPoolExecutor(5) as ex:
    res = list(ex.map(search, sc["terms"]))
for q, d in res:
    ls = d.get("listings") or []
    print("SEARCH", json.dumps([q, len(ls), d.get("has_next_page"), d.get("credits_remaining")]))
    for n, l in enumerate(ls):
        if l["id"] not in first:
            first[l["id"]] = 1
            loc = l.get("location") or {}
            print("ITEM", json.dumps([q, n, l["id"], l.get("title"), (l.get("price") or {}).get("amount"),
                  loc.get("city"), loc.get("state"), l.get("creation_time"), l.get("is_sold"), l.get("is_pending")]))
            if n < 3 and len(sample) < 24:
                sample.append(l["id"])
if len(sys.argv) > 1:
    with ThreadPoolExecutor(5) as ex:
        for i, t in ex.map(item, sample):
            print("TIME", json.dumps([i, t]))
