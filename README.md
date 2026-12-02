# PS5 Pro Stock Checker (AU)

Checks Australian retailers for PS5 Pro stock every ~10 minutes using GitHub Actions (free for public repos) and sends a push notification to your phone via [ntfy](https://ntfy.sh) when something comes back in stock.

- One alert per restock: state is kept in `state.json`, and you're only notified when a product goes from out of stock to in stock.
- If a retailer fails 6 checks in a row (blocked or page changed), you get a low-priority warning, and another when it recovers.

## Setup

1. **Install the ntfy app** (iOS / Android) and subscribe to a topic. Use a long random name, since anyone who knows the topic can read it, e.g. `ps5pro-` followed by `openssl rand -hex 12` output.
2. **Create a public GitHub repo** and push this code.
3. **Add the secret:** repo → Settings → Secrets and variables → Actions → New repository secret → name `NTFY_TOPIC`, value = your topic.
4. **Run it once manually:** Actions tab → "Check PS5 Pro stock" → Run workflow. Check the log shows a status per retailer.

## Products

Edit `products.json`. Each entry:

```json
{
  "id": "jbhifi-ps5-pro",
  "retailer": "JB Hi-Fi",
  "name": "PS5 Pro Console",
  "url": "https://...",
  "detect": "auto",
  "in_stock_markers": ["add to cart"],
  "out_of_stock_markers": ["sold out"]
}
```

- `detect`: `auto` (default) reads schema.org `availability` (JSON-LD or microdata) from the page, then falls back to markers. Use `schema` or `markers` to force one.
- Markers are case-insensitive substrings of the raw HTML. Out-of-stock markers take precedence.
- `enabled: false` skips a product (Big W and Harvey Norman are disabled because their bot protection blocks the checker).
- A 404/410 response counts as out of stock (retailer delisted the page), so you'll still be alerted if it's relisted at the same URL.

## Running locally

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest
.venv/bin/python checker.py --dry-run          # check everything, print results, don't notify or save
NTFY_TOPIC=your-topic .venv/bin/python checker.py --test-notify   # send a test push
.venv/bin/pytest
```

## Limitations

- GitHub's cron isn't precise; runs can be delayed 5–15+ minutes when GitHub is busy.
- Some retailers (especially Amazon) may block requests from cloud IPs. You'll get a "check failing" alert if that happens.
- Retailers change product URLs when they relist items, so `products.json` may need occasional updates.
