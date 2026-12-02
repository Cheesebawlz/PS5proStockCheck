#!/usr/bin/env python3
"""PS5 Pro stock checker for Australian retailers.

Fetches each product page in products.json, works out whether it is in stock,
and sends an ntfy push notification when a product goes from not-in-stock to
in-stock. State is persisted in state.json so each restock alerts only once.
"""
import argparse
import json
import os
import random
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from bs4 import BeautifulSoup
from curl_cffi import requests

ROOT = Path(__file__).parent
PRODUCTS_FILE = ROOT / "products.json"
STATE_FILE = ROOT / "state.json"

IN_STOCK = "IN_STOCK"
OUT_OF_STOCK = "OUT_OF_STOCK"
UNKNOWN = "UNKNOWN"
ERROR = "ERROR"

# Consecutive UNKNOWN/ERROR runs before a "retailer looks blocked" alert (~1 hr at 10 min).
FAILURE_ALERT_THRESHOLD = 6

# schema.org ItemAvailability values. Anything that lets you place an order counts as in stock.
IN_STOCK_AVAILABILITY = {
    "instock", "preorder", "presale", "limitedavailability", "onlineonly", "backorder",
}
OUT_OF_STOCK_AVAILABILITY = {
    "outofstock", "soldout", "discontinued", "instoreonly",
}

HEADERS = {"Accept-Language": "en-AU,en;q=0.9"}


class Delisted(Exception):
    """The product page no longer exists (404/410), so it can't be bought."""


def fetch(url):
    """Return (html, error). One retry with backoff on failure. Raises Delisted on 404/410."""
    last_error = None
    for attempt in range(2):
        try:
            resp = requests.get(url, impersonate="chrome", headers=HEADERS, timeout=30)
            if resp.status_code == 200:
                return resp.text, None
            if resp.status_code in (404, 410):
                raise Delisted(f"HTTP {resp.status_code}")
            last_error = f"HTTP {resp.status_code}"
        except Delisted:
            raise
        except Exception as e:  # network errors, timeouts, TLS failures
            last_error = f"{type(e).__name__}: {e}"
        if attempt == 0:
            time.sleep(5 + random.uniform(0, 3))
    return None, last_error


def _find_availability(node, found):
    """Recursively collect every `availability` value in a JSON-LD structure."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "availability" and isinstance(value, str):
                found.append(value)
            else:
                _find_availability(value, found)
    elif isinstance(node, list):
        for item in node:
            _find_availability(item, found)


def detect_structured(soup):
    """Status from schema.org availability (JSON-LD or microdata), or None if the page has none."""
    found = []
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            _find_availability(json.loads(script.string or script.get_text()), found)
        except (json.JSONDecodeError, TypeError):
            continue
    # Microdata, e.g. <meta itemprop="availability" content="https://schema.org/InStock"/>
    for tag in soup.find_all(attrs={"itemprop": "availability"}):
        value = tag.get("content") or tag.get("href")
        if value:
            found.append(value)
    # "https://schema.org/InStock" -> "instock"
    values = {v.rstrip("/").rsplit("/", 1)[-1].lower() for v in found}
    if values & IN_STOCK_AVAILABILITY:
        return IN_STOCK
    if values & OUT_OF_STOCK_AVAILABILITY:
        return OUT_OF_STOCK
    return None


def detect_markers(html, product):
    """Status from case-insensitive substrings in the raw HTML, or None.

    Out-of-stock markers win, since pages often show "Add to cart" for related products.
    """
    text = html.lower()
    if any(m.lower() in text for m in product.get("out_of_stock_markers", [])):
        return OUT_OF_STOCK
    if any(m.lower() in text for m in product.get("in_stock_markers", [])):
        return IN_STOCK
    return None


def detect(html, product):
    """Work out stock status for a product page.

    product["detect"] picks the strategy: "auto" (schema.org data, then markers), "schema" or "markers".
    """
    method = product.get("detect", "auto")
    status = None
    if method in ("auto", "schema"):
        status = detect_structured(BeautifulSoup(html, "html.parser"))
    if status is None and method in ("auto", "markers"):
        status = detect_markers(html, product)
    return status or UNKNOWN


def notify(title, message, click_url=None, priority="default", tags="video_game"):
    topic = os.environ.get("NTFY_TOPIC")
    if not topic:
        print(f"  [no NTFY_TOPIC set] {title}: {message}")
        return
    server = os.environ.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
    headers = {"Title": title, "Priority": priority, "Tags": tags}
    if click_url:
        headers["Click"] = click_url
    resp = requests.post(f"{server}/{topic}", data=message.encode("utf-8"), headers=headers, timeout=30)
    resp.raise_for_status()


def load_json(path, default):
    return json.loads(path.read_text()) if path.exists() else default


def update_state(product, status, prev, send):
    """Apply one check result to a product's state, sending any alerts. Returns the new state."""
    state = dict(prev)
    label = f"{product['retailer']} – {product['name']}"

    if status in (IN_STOCK, OUT_OF_STOCK):
        if state.get("failure_alerted"):
            send(f"{product['retailer']} check working again", label, product["url"], "low", "white_check_mark")
        state["consecutive_failures"] = 0
        state["failure_alerted"] = False
        if status != state.get("status"):
            if status == IN_STOCK:
                send(f"PS5 Pro IN STOCK at {product['retailer']}", f"{label}\nTap to open.",
                     product["url"], "urgent", "rotating_light,video_game")
            state["status"] = status
            state["last_change"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    else:
        # Keep the last known status so a blip (IN -> ERROR -> IN) doesn't re-alert.
        state["consecutive_failures"] = state.get("consecutive_failures", 0) + 1
        if state["consecutive_failures"] == FAILURE_ALERT_THRESHOLD:
            send(f"{product['retailer']} check failing",
                 f"{label}: {FAILURE_ALERT_THRESHOLD} checks in a row returned {status}. "
                 "The site may be blocking the checker or the page changed.",
                 product["url"], "low", "warning")
            state["failure_alerted"] = True
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="print results; don't notify or save state")
    parser.add_argument("--test-notify", action="store_true", help="send a test notification and exit")
    args = parser.parse_args()

    if args.test_notify:
        notify("PS5 stock checker test", "Notifications are working.", tags="white_check_mark")
        print("Test notification sent.")
        return

    # Without a topic, alerts would be swallowed while state still records the restock.
    if not args.dry_run and not os.environ.get("NTFY_TOPIC"):
        sys.exit("NTFY_TOPIC is not set; refusing to run (use --dry-run to test without notifying).")

    products = [p for p in load_json(PRODUCTS_FILE, []) if p.get("enabled", True)]
    state = load_json(STATE_FILE, {})
    send = (lambda *a: print(f"  [dry-run notify] {a[0]}: {a[1]}")) if args.dry_run else notify

    for i, product in enumerate(products):
        if i:
            time.sleep(random.uniform(2, 5))
        try:
            html, error = fetch(product["url"])
            status = detect(html, product) if html else ERROR
        except Delisted as e:
            status, error = OUT_OF_STOCK, f"{e}, page delisted"
        print(f"{product['retailer']:<14} {status:<13} {product['name']}" + (f"  ({error})" if error else ""))
        try:
            state[product["id"]] = update_state(product, status, state.get(product["id"], {}), send)
        except Exception as e:  # a failed notification shouldn't stop the other checks
            print(f"  notification failed: {e}", file=sys.stderr)

    if not args.dry_run:
        STATE_FILE.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
