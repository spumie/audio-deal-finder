# Vintage Audio Deal Finder (Scottsdale, 40 mi)

Scans Craigslist, eBay, and EstateSales.net every 20 minutes. Each listing is scored against a
price guide of about 100 vintage models, and you get a phone push when something is worth your time.

Every alert gives you two numbers:
- **Flip profit**: the low end of typical market price minus the asking price (plus shipping and
  eBay fees when it ships).
- **Keeper score (1-10)**: how much the piece is worth owning for sound, reputation and cool factor.

| Tier | Meaning |
|---|---|
| 🔥 STEAL | At or under 50% of typical price, with at least $100 of flip profit |
| 💎 RARE | A model that rarely turns up locally, at or under the middle of its market range, or an estate sale that names a high-end brand |
| 💰 DEAL | At or under 75% of typical price, with at least $100 of flip profit |
| 🎧 KEEPER | Gear rated 8/10 or higher for keeping, at a fair price |
| 👀 CHECK | A model that isn't in the guide, from Pioneer, Yamaha, Sansui, Kenwood or Marantz, at $150 or less and looking vintage. Goes in the email digest only. |

## What each source can and can't do

| Source | Status | How |
|---|---|---|
| Craigslist (Phoenix, 40 mi around Scottsdale) | ✅ Works, tested live | The same JSON feed the Craigslist site uses, newest first |
| eBay local pickup (40 mi) | ✅ Built, needs your free key | Official eBay Browse API |
| eBay nationwide (shipped) | ✅ Built, needs your free key | Same API. Shipping is added to the cost, so only strong finds get through. |
| ShopGoodwill.com (nationwide auctions) | ✅ Works, tested live | Hourly. Auctions alert only in their last ~8 hours (current bid shown; final will be higher). Buy Now items anytime. Pickup-only lots skipped. Shipping estimated. |
| EstateSales.net | ✅ Works, tested live | Reads each sale's description **and photo captions** for brand names. Checked every 3 hours. |
| Facebook Marketplace | ✅ Built, needs a ScrapeCreators key (paid after a free trial) | Logged-out search API, no Facebook account used. See "Facebook" below. |
| OfferUp | ❌ Blocked | Bot protection blocks automated access. Use OfferUp's saved-search alerts in its app. |
| Estate sale photos with no captions | ❌ Not possible | Not possible without reading images. Skim the RARE/CHECK estate alerts. |

## Setup (about 20 minutes, one time)

### 1. Phone alerts (free, 2 min)
1. Install the **ntfy** app (iOS or Android).
2. Subscribe to a topic name nobody could guess, like `your-random-topic-name`. Anyone who knows the
   name can read it, so keep it random.
3. Use that name as `NTFY_TOPIC` below.

Optional: email digests (`ALERT_EMAIL_TO`, `SMTP_USER`, and `SMTP_PASSWORD` set to a Gmail
App Password), or a Discord channel (`DISCORD_WEBHOOK_URL`).

### 2. eBay key (free, 10 min)
1. Sign up at developer.ebay.com, then go to *Application Keys* and create a **Production** keyset.
2. eBay asks about "Marketplace account deletion notifications". Choose the **exemption**, since
   this tool stores no eBay user data.
3. Copy **App ID** into `EBAY_CLIENT_ID` and **Cert ID** into `EBAY_CLIENT_SECRET`.

### 3. Run it on GitHub, free, every 20 min, nothing on your computer
1. Create a **private** GitHub repo and upload this folder (keep `.github/workflows/scan.yml`).
2. In the repo, go to Settings → Secrets and variables → Actions, and add the secrets above.
3. Go to Actions → "Vintage audio deal scan" → **Run workflow** for the first scan. After that it
   runs by itself. Each run's `latest-finds` artifact has an HTML page of everything currently flagged.

The first run alerts you on every deal that's already listed. After that you only hear about new
listings and price drops of 10% or more.

### Or run it on your own computer
```bash
pip install -r requirements.txt
export NTFY_TOPIC=your-random-topic-name EBAY_CLIENT_ID=... EBAY_CLIENT_SECRET=...
python -m dealfinder --dry-run --show-all   # look first, no alerts sent
python -m dealfinder --loop 20              # keep scanning every 20 min
```
Open `reports/latest.html` for a page of everything currently flagged.

## Facebook Marketplace
**Main route: the ScrapeCreators search API.** Each daytime scan runs the `fb_search` searches in
`config.yaml` and scores the results like Craigslist. No Facebook account is involved.
1. Sign up at [scrapecreators.com](https://scrapecreators.com) (100 free credits) and copy your API key.
2. Add it as the repo secret `SCRAPECREATORS_API_KEY`.

One search costs 1 credit. Ten terms on about 20 scans a day is about 6,000 credits a month. If credits
run out you get one push saying Facebook is paused. In the trial the newest listings were about 15 minutes old.

Other options:
1. **Facebook's own alerts**: in Marketplace, search for e.g. "Sansui" with a 40 mi radius and tap
   **Notify me / Save search** for each brand. FB may then push new matches to you. It's free but
   unreliable, and there's no risk to your account. Paste anything interesting into the project
   thread for scoring.
2. **This tool's Facebook scanner, on your computer**, using your logged-in session (adapted from
   your old Audio Hunter tool):
   ```bash
   pip install playwright && playwright install chromium
   python -m dealfinder.facebook --login     # log in once in the window that opens
   ```
   Then set `facebook: {enabled: true}` in `config.yaml` and run `python -m dealfinder --loop 20`.
   **Risk:** this is against Facebook's terms, and FB may challenge or restrict the account. It
   searches only 8 terms every 45 minutes to stay gentle.
3. Keep sending screenshots to the project thread, as you do now.

## 1970s only
`config.yaml` has `era: [1970, 1979]`. Every model in `price_guide.yaml` has production `years`, and
models made entirely outside the era are ignored (e.g. JBL 4408A, Marantz Model 7).
Models that span the 70s (e.g. Klipsch Heresy, Yamaha NS-1000M) still count. For unknown models, titles
naming a non-70s year/decade ("1986", "80s") or 80s-style model numbers (VSX-, KR-A, RX-V...) are skipped.
Change `era` to e.g. `[1965, 1985]` any time to widen it.

## Facebook alerts forwarded from your Android phone
1. Make up a second random topic name (not your alerts topic) and add it as secret `NTFY_INBOX_TOPIC`.
2. Install **MacroDroid** (free) and create a macro:
   Trigger: Notification Received, app Facebook, text contains `$`.
   Action: HTTP Request, POST to `https://ntfy.sh/<inbox topic>`, body `[notification_title] [notification]`.
3. Each scan reads that topic and scores the forwarded listings.

## Excluded
All Nakamichi and McIntosh gear and all car audio (in-dash, head units, "mobile", Pioneer KE/KP car decks, etc.) are skipped via `exclude_words` in `config.yaml`.

## Tuning
- **`price_guide.yaml` is the brain, and the "Vintage gear price guide" Claude Sheet is where you edit it**
  (one model per row). Its values are starting estimates (Dec 2026), not verified sold comps.
  Correct a range whenever you learn real prices, then ask Claude to "update the scanner".
  Claude reads the sheet and runs `tools/sheet_to_guide.py`, which checks every row, lists what
  changed and rewrites `price_guide.yaml`. Don't edit that file by hand: the next sync replaces it.
- `config.yaml` holds the thresholds, search terms, brands, home location and radius, and the
  junk/part/modern word filters.
- The models have to appear in the listing **title**. Vague titles like "vintage stereo speakers"
  only produce alerts at estate sales or under CHECK.
