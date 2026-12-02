import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from checker import (  # noqa: E402
    ERROR, FAILURE_ALERT_THRESHOLD, IN_STOCK, OUT_OF_STOCK, UNKNOWN, detect, update_state,
)

PRODUCT = {"id": "test", "retailer": "Test", "name": "PS5 Pro", "url": "https://example.com/ps5-pro"}


def page(jsonld=None, body=""):
    script = f'<script type="application/ld+json">{json.dumps(jsonld)}</script>' if jsonld else ""
    return f"<html><head>{script}</head><body>{body}</body></html>"


def product_ld(availability):
    return {"@type": "Product", "name": "PS5 Pro", "offers": {"@type": "Offer", "availability": availability}}


def test_jsonld_in_stock():
    assert detect(page(product_ld("https://schema.org/InStock")), PRODUCT) == IN_STOCK


def test_jsonld_out_of_stock():
    assert detect(page(product_ld("http://schema.org/OutOfStock")), PRODUCT) == OUT_OF_STOCK


def test_jsonld_preorder_counts_as_in_stock():
    assert detect(page(product_ld("PreOrder")), PRODUCT) == IN_STOCK


def test_jsonld_graph_and_offer_list():
    ld = {"@graph": [{"@type": "WebPage"}, {"@type": "Product", "offers": [
        {"availability": "https://schema.org/OutOfStock"},
        {"availability": "https://schema.org/InStock"},
    ]}]}
    assert detect(page(ld), PRODUCT) == IN_STOCK


def test_invalid_jsonld_is_ignored():
    html = '<script type="application/ld+json">{not json</script>'
    assert detect(html, PRODUCT) == UNKNOWN


def test_markers_fallback():
    product = {**PRODUCT, "in_stock_markers": ["Add to Cart"], "out_of_stock_markers": ["Currently unavailable"]}
    assert detect(page(body="<button>Add to cart</button>"), product) == IN_STOCK
    assert detect(page(body="Currently unavailable <button>Add to cart</button>"), product) == OUT_OF_STOCK


def test_markers_only_ignores_jsonld():
    product = {**PRODUCT, "detect": "markers", "out_of_stock_markers": ["sold out"]}
    assert detect(page(product_ld("InStock"), body="Sold out"), product) == OUT_OF_STOCK


def test_no_signal_is_unknown():
    assert detect(page(body="hello"), PRODUCT) == UNKNOWN


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, title, *args):
        self.calls.append(title)


def test_restock_alerts_once():
    send = Recorder()
    state = update_state(PRODUCT, OUT_OF_STOCK, {}, send)
    state = update_state(PRODUCT, IN_STOCK, state, send)
    state = update_state(PRODUCT, IN_STOCK, state, send)
    assert len(send.calls) == 1 and "IN STOCK" in send.calls[0]
    assert state["status"] == IN_STOCK


def test_error_blip_does_not_realert():
    send = Recorder()
    state = update_state(PRODUCT, IN_STOCK, {"status": IN_STOCK}, send)
    state = update_state(PRODUCT, ERROR, state, send)
    state = update_state(PRODUCT, IN_STOCK, state, send)
    assert send.calls == []


def test_failure_alert_and_recovery():
    send = Recorder()
    state = {"status": OUT_OF_STOCK}
    for _ in range(FAILURE_ALERT_THRESHOLD + 2):
        state = update_state(PRODUCT, ERROR, state, send)
    assert len(send.calls) == 1 and "failing" in send.calls[0]
    state = update_state(PRODUCT, OUT_OF_STOCK, state, send)
    assert len(send.calls) == 2 and "working again" in send.calls[1]
    assert state["consecutive_failures"] == 0


def test_microdata_availability():
    html = '<div itemprop="offers"><meta itemprop="availability" content="https://schema.org/OutOfStock"/></div>'
    assert detect(html, PRODUCT) == OUT_OF_STOCK
    html = '<div itemprop="offers"><link itemprop="availability" href="https://schema.org/InStock"/></div>'
    assert detect(html, PRODUCT) == IN_STOCK
