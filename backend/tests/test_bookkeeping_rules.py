"""Pure helpers in services/bookkeeping.py and the accuracy-eval scorer."""

from datetime import date

import pytest

from app.services.bookkeeping import check_total, parse_date, to_amount
from evals.receipt_accuracy import score_receipt, summarize


@pytest.mark.parametrize(
    "raw, amount",
    [(99, 99.0), (12.5, 12.5), ("1,234.50", 1234.5), ("Rs. 99", 99.0), ("₹ 2,000", 2000.0), ("", None), (None, None), (True, None)],
)
def test_to_amount(raw, amount):
    assert to_amount(raw) == amount


@pytest.mark.parametrize(
    "raw, parsed",
    [
        ("2026-03-14", date(2026, 3, 14)),
        ("14/03/2026", date(2026, 3, 14)),
        ("14-03-26", date(2026, 3, 14)),
        ("14 Mar 2026", date(2026, 3, 14)),
        ("March 14, 2026", date(2026, 3, 14)),
        ("not a date", None),
        (None, None),
    ],
)
def test_parse_date(raw, parsed):
    assert parse_date(raw) == parsed


def test_check_total_tolerance():
    assert check_total([100, 200], 300.40) is None  # within the 0.50 round-off allowance
    assert check_total([100, 200], 301.00) is not None
    assert check_total([], 300) == "no line items to check the total against"
    assert check_total([100, None], 100) == "a line item has no amount"
    assert check_total([100], 118, tax=18, discount=-0.0) is None


def test_accuracy_scorer_compares_field_by_field():
    truth = {
        "file": "cafe-01.jpg",
        "store_name": "Koramangala Coffee House",
        "date": "14/03/2026",
        "total": "1039.50",
        "tax": "",  # blank = not scored
        "currency": "INR",
        "category": "food",
        "item_count": "3",
    }
    predicted = {
        "store_name": "KORAMANGALA COFFEE HOUSE.",
        "date": "2026-03-14",
        "total": 1039.5,
        "currency": "inr",
        "category": "travel",
        "items": [{}, {}],
    }
    scores = score_receipt(truth, predicted)
    assert scores == {
        "store_name": True,
        "date": True,
        "total": True,
        "tax": None,
        "currency": True,
        "category": False,
        "item_count": False,
    }
    missing = score_receipt(truth, None)  # Claude didn't recognise a receipt at all
    summary = summarize([scores, missing])
    assert summary["store_name"] == (1, 2)
    assert summary["tax"] == (0, 0)
