"""Accessibility checks for the standalone merchant review page."""

import os
import re
from pathlib import Path

import pytest

PAGE = (Path(__file__).resolve().parents[2] / "mcp_server" / "review.html").read_text(
    encoding="utf-8"
)


def test_review_decisions_have_order_context_and_a_focus_target():
    label = re.search(r"""setAttribute\(\s*['"]aria-label['"],\s*(.+?)\)""", PAGE)
    assert label
    for field in ("label", "items", "amount", "r.id"):
        assert field in label[1]
    status = re.search(r'<aside\b[^>]*id="status"[^>]*>', PAGE)
    assert status and 'role="status"' in status[0] and 'tabindex="-1"' in status[0]
    assert re.search(r"""if\s*\(update\)\s*\$\(['"]#status['"]\)\.focus\(\)""", PAGE)


def test_reviewer_input_border_contrasts_with_white():
    border = re.search(r"input\{border:1px solid #([0-9a-fA-F]{6});", PAGE)
    assert border, "Expected a visible reviewer input border"
    rgb = bytes.fromhex(border[1])

    def linear(value):
        s = value / 255
        return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4

    luminance = 0.2126 * linear(rgb[0]) + 0.7152 * linear(rgb[1]) + 0.0722 * linear(rgb[2])
    assert 1.05 / (luminance + 0.05) >= 3


def test_recorded_orders_render_as_a_table_not_raw_json():
    assert "<pre" not in PAGE
    assert "JSON.stringify(result.orders" not in PAGE
    assert "No orders yet." in PAGE
    for header in ("Order", "When", "Items", "Amount"):
        assert f"'{header}'" in PAGE
    assert "th.scope='col'" in PAGE
    # Newest first, and paise converted to rupees when no formatted amount is sent.
    assert "(b.created_at||0)-(a.created_at||0)" in PAGE
    assert "order.amount_paise/100" in PAGE
    assert "currency:'INR'" in PAGE
    # Order fields go through the text-only helper, never innerHTML.
    assert "innerHTML" not in PAGE
    assert "element('td',items)" in PAGE


def test_recorded_orders_table_shows_newest_first_and_escapes_product_names():
    pw = pytest.importorskip("playwright.sync_api")
    orders: list[dict] = []

    def respond(route):
        if route.request.url == "http://localhost/review":
            return route.fulfill(content_type="text/html", body=PAGE)
        if route.request.url == "http://localhost/reviews":
            return route.fulfill(json={"audit": {"ok": True}, "orders": orders, "reviews": []})
        return route.abort()

    with pw.sync_playwright() as p:
        browser = p.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL"))
        page = browser.new_page()
        page.set_default_timeout(10000)
        page.route("**/*", respond)
        page.goto("http://localhost/review")
        page.fill("#key", "test-review-token")
        page.click("form button")
        page.click("summary")
        pw.expect(page.locator("#orders")).to_contain_text("No orders yet.")

        orders.extend(
            [
                {
                    "order_id": "ord_old",
                    "created_at": 1_700_000_000,
                    "items": [{"sku": "NB-1", "qty": 1, "name": "Notebook"}],
                    "amount_paise": 12000,
                    "proposal_hash": "old-hash",
                },
                {
                    "order_id": "ord_new",
                    "created_at": 1_700_003_600,
                    "items": [{"sku": "PEN-1", "qty": 2, "name": "<b>Gel Pen</b>"}],
                    "amount_paise": 10050,
                    "proposal_hash": "new-hash",
                },
            ]
        )
        page.click("#refresh")

        rows = page.locator("#orders tbody tr")
        pw.expect(rows).to_have_count(2)
        # Newest first, quantities shown, paise shown as rupees.
        pw.expect(rows.nth(0)).to_contain_text("ord_new")
        pw.expect(rows.nth(0)).to_contain_text("2 × <b>Gel Pen</b>")
        pw.expect(rows.nth(0)).to_contain_text("₹100.50")
        pw.expect(rows.nth(1)).to_contain_text("ord_old")
        pw.expect(rows.nth(1)).to_contain_text("1 × Notebook")
        pw.expect(rows.nth(1)).to_contain_text("₹120.00")
        # The product name is text, not markup, and stored hashes stay hidden.
        assert page.locator("#orders b").count() == 0
        assert "proposal_hash" not in page.locator("#orders").inner_text()
        assert "new-hash" not in page.locator("#orders").inner_text()
        browser.close()
