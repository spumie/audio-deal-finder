"""Temporary: compare Facebook search settings. Removed after the trial."""
import json, os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import requests, yaml
cfg = yaml.safe_load(open("config.yaml")); h = cfg["home"]
H = {"x-api-key": os.environ["SCRAPECREATORS_API_KEY"].strip()}
S, N = "suggested", "creation_time_descend"
JOBS = [(q, S, "last_7_days") for q in ["marantz", "pioneer receiver", "sansui", "vintage speakers", "jbl speakers", "klipsch"]] + \
       [(q, S, "last_24_hours") for q in ["marantz", "pioneer receiver", "vintage speakers", "klipsch"]] + \
       [(q, N, "last_24_hours") for q in ["marantz receiver", "vintage receiver", "marantz"]]
def go(j):
    q, s, d = j
    r = requests.get("https://api.scrapecreators.com/v1/facebook/marketplace/search", headers=H, timeout=60, params={
        "query": q, "lat": h["lat"], "lng": h["lon"], "radius_km": 97, "sort_by": s, "date_listed": d,
        "delivery_method": "local_pickup", "availability": "available"})
    return j, r.json() if r.status_code == 200 else {"err": r.text[:200]}
print("NOW", datetime.now(timezone.utc).isoformat())
with ThreadPoolExecutor(5) as ex:
    for j, d in ex.map(go, JOBS):
        ls = d.get("listings") or []
        print("SEARCH", json.dumps([*j, len(ls), d.get("credits_remaining"), d.get("err")]))
        for n, l in enumerate(ls):
            loc = l.get("location") or {}
            print("ITEM", json.dumps([*j, n, l["id"], l.get("title"), (l.get("price") or {}).get("amount"),
                  loc.get("city"), loc.get("state"), l.get("creation_time"), l.get("is_sold"), l.get("is_pending")]))
