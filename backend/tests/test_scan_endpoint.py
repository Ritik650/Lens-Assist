"""POST /api/scan end to end, with the Claude call replaced by a saved sample response."""

import pytest

from app.models.scan import Expense
from app.services.bookkeeping import EXPENSE_CATEGORIES
from tests.conftest import load_fixture

TINY_IMAGE = "aGVsbG8="  # the image is never decoded: Claude is mocked


def _prompt_text(call: dict) -> str:
    return call["messages"][0]["content"][1]["text"]


def test_receipt_scan_saves_an_expense(client, auth, mock_claude):
    resp = client.post("/api/scan", json={"image": TINY_IMAGE, "scan_mode": "receipt"}, headers=auth)

    assert resp.status_code == 200
    body = resp.json()
    assert body["detected_type"] == "receipt"
    assert body["bookkeeping"]["record_type"] == "expense"
    assert body["bookkeeping"]["category"] == "food"
    assert body["bookkeeping"]["needs_review"] is False

    [expense] = client.get("/api/expenses", headers=auth).json()
    assert expense["store_name"] == "Koramangala Coffee House"
    assert expense["total"] == 1039.5

    # The scan detail screen gets the same bookkeeping block.
    detail = client.get(f"/api/scan/{body['id']}", headers=auth).json()
    assert detail["bookkeeping"]["id"] == expense["id"]


def test_receipt_prompt_offers_only_the_fixed_categories(client, auth, mock_claude):
    client.post("/api/scan", json={"image": TINY_IMAGE, "scan_mode": "receipt"}, headers=auth)

    prompt = _prompt_text(mock_claude.calls[0])
    assert "exactly one of: " + " | ".join(EXPENSE_CATEGORIES) in prompt
    assert "receipt_info" in prompt
    assert "invoice_info" not in prompt


def test_invoice_mode_uses_the_invoice_schema_and_creates_a_payable(client, auth, mock_claude):
    mock_claude.text = load_fixture("claude_invoice_response.json")
    resp = client.post("/api/scan", json={"image": TINY_IMAGE, "scan_mode": "invoice"}, headers=auth)

    assert resp.status_code == 200
    assert resp.json()["bookkeeping"]["record_type"] == "payable"
    prompt = _prompt_text(mock_claude.calls[0])
    for field in ("invoice_number", "due_date", "tax_breakdown", "vendor_tax_id"):
        assert field in prompt
    [payable] = client.get("/api/payables", headers=auth).json()
    assert payable["invoice_number"] == "SOS/2026/0147"


def test_json_wrapped_in_code_fences_is_accepted(client, auth, mock_claude):
    mock_claude.text = "```json\n" + load_fixture("claude_receipt_response.json") + "\n```"
    resp = client.post("/api/scan", json={"image": TINY_IMAGE, "scan_mode": "receipt"}, headers=auth)
    assert resp.status_code == 200
    assert resp.json()["bookkeeping"]["record_type"] == "expense"


@pytest.mark.parametrize("bad_reply", ["Sorry, I can't read this image.", '{"detected_type": "receipt",'])
def test_unparseable_reply_returns_500_and_saves_nothing(client, db, auth, mock_claude, bad_reply):
    mock_claude.text = bad_reply
    resp = client.post("/api/scan", json={"image": TINY_IMAGE, "scan_mode": "receipt"}, headers=auth)
    assert resp.status_code == 500
    assert db.query(Expense).count() == 0
