"""_auto_save_records: what a scan result turns into in the database."""

import json

import pytest

from app.models.payable import Payable
from app.models.scan import Expense, PlantCollection
from app.routers.scan import _auto_save_records
from tests.conftest import fixture_json


@pytest.fixture
def receipt_result():
    return fixture_json("claude_receipt_response.json")


@pytest.fixture
def save(db, user_id, make_scan):
    def _save(result: dict):
        scan = make_scan(result.get("detected_type") or "unknown")
        return _auto_save_records(db, scan, result, user_id), scan

    return _save


def test_receipt_is_saved_with_claudes_category(db, save, receipt_result):
    record, scan = save(receipt_result)

    expense = db.query(Expense).one()
    assert expense.scan_id == scan.id
    assert expense.store_name == "Koramangala Coffee House"
    assert expense.date == "2026-03-14"
    assert expense.total == 1039.5
    assert expense.tax == 49.5
    assert expense.currency == "INR"
    assert expense.category == "food"
    assert len(json.loads(expense.items)) == 3
    assert record == {
        "record_type": "expense",
        "id": expense.id,
        "category": "food",
        "needs_review": False,
        "review_reason": None,
        "duplicate_of": None,
    }


@pytest.mark.parametrize(
    "claude_says, saved",
    [
        ("travel", "travel"),
        ("Office Supplies", "office supplies"),
        ("office_supplies", "office supplies"),
        (" Software ", "software"),
        ("groceries", "other"),  # not on the list
        (None, "other"),
    ],
)
def test_category_is_limited_to_the_fixed_list(db, save, receipt_result, claude_says, saved):
    receipt_result["receipt_info"]["category"] = claude_says
    save(receipt_result)
    assert db.query(Expense).one().category == saved


def test_total_mismatch_sets_needs_review(db, save, receipt_result):
    receipt_result["receipt_info"]["total"] = 1139.5  # 100 more than items + tax
    record, _ = save(receipt_result)

    expense = db.query(Expense).one()
    assert expense.needs_review is True
    assert "off by +100.00" in expense.review_reason
    assert record["needs_review"] is True


def test_discount_and_round_off_do_not_trigger_review(db, save, receipt_result):
    info = receipt_result["receipt_info"]
    info["discount"] = 100.0
    info["total"] = 940.0  # 990 + 49.5 - 100 = 939.5, rounded off to 940
    save(receipt_result)
    assert db.query(Expense).one().needs_review is False


def test_missing_total_sets_needs_review(db, save, receipt_result):
    receipt_result["receipt_info"]["total"] = None
    save(receipt_result)
    expense = db.query(Expense).one()
    assert expense.needs_review is True
    assert expense.review_reason == "total missing"


def test_same_store_date_and_total_is_flagged_as_duplicate(db, save, receipt_result):
    first, _ = save(receipt_result)
    again = fixture_json("claude_receipt_response.json")
    again["receipt_info"]["store_name"] = "  koramangala   COFFEE house "
    second, _ = save(again)

    assert first["duplicate_of"] is None
    assert second["duplicate_of"] == first["id"]
    assert second["needs_review"] is True
    assert f"possible duplicate of expense {first['id']}" in second["review_reason"]
    assert db.query(Expense).count() == 2  # kept, but flagged


def test_same_store_different_total_is_not_a_duplicate(save, receipt_result):
    save(receipt_result)
    other = fixture_json("claude_receipt_response.json")
    other["receipt_info"]["items"].append({"name": "Water", "quantity": 1, "price": 60.0})
    other["receipt_info"]["total"] = 1099.5
    record, _ = save(other)
    assert record["duplicate_of"] is None
    assert record["needs_review"] is False


def test_receipt_dates_are_stored_as_iso(db, save, receipt_result):
    receipt_result["receipt_info"]["date"] = "14/03/2026"
    save(receipt_result)
    assert db.query(Expense).one().date == "2026-03-14"


@pytest.mark.parametrize(
    "result",
    [
        {"detected_type": "food", "product_name": "Granola", "receipt_info": None},
        {"detected_type": "receipt", "receipt_info": None},
        {"detected_type": "unknown", "confidence": 0.2},
    ],
)
def test_no_expense_without_receipt_info(db, save, result):
    record, _ = save(result)
    assert record is None
    assert db.query(Expense).count() == 0


def test_invoice_is_saved_as_payable(db, save):
    record, scan = save(fixture_json("claude_invoice_response.json"))

    payable = db.query(Payable).one()
    assert payable.scan_id == scan.id
    assert payable.vendor_name == "Sharma Office Solutions"
    assert payable.invoice_number == "SOS/2026/0147"
    assert payable.due_date == "2026-04-01"
    assert payable.tax_total == 1458.0
    assert payable.total == 9558.0
    assert payable.status == "unpaid"
    assert payable.needs_review is False
    assert [t["type"] for t in json.loads(payable.tax_breakdown)] == ["CGST", "SGST"]
    assert record["record_type"] == "payable"
    assert db.query(Expense).count() == 0


def test_invoice_with_same_vendor_and_number_is_flagged(save):
    first, _ = save(fixture_json("claude_invoice_response.json"))
    second, _ = save(fixture_json("claude_invoice_response.json"))
    assert second["duplicate_of"] == first["id"]
    assert second["needs_review"] is True


def test_invoice_tax_total_falls_back_to_breakdown(db, save):
    result = fixture_json("claude_invoice_response.json")
    result["invoice_info"]["tax_total"] = None
    save(result)
    payable = db.query(Payable).one()
    assert payable.tax_total == 1458.0
    assert payable.needs_review is False


def test_plant_scans_are_still_saved(db, save):
    record, _ = save(
        {"detected_type": "plant", "plant_info": {"common_name": "Pothos", "species": "Epipremnum aureum", "pet_safe": False}}
    )
    assert record is None
    plant = db.query(PlantCollection).one()
    assert plant.plant_name == "Pothos"
    assert plant.is_pet_safe is False
