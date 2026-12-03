"""GET /api/expenses/export?format=qbo and the /api/payables endpoints."""

import csv
import io

from app.models.payable import Payable
from tests.conftest import auth_header, make_user


def _rows(resp) -> list:
    return list(csv.reader(io.StringIO(resp.text)))


# --- QuickBooks export ---------------------------------------------------------------


def test_qbo_export_has_three_columns_and_negative_amounts(client, auth, add_expense):
    add_expense(store_name="Koramangala Coffee House", category="food", date="2026-03-14", total=1039.5)
    add_expense(store_name="Uber", category="travel", date="2026-03-02", total=245.0)

    resp = client.get("/api/expenses/export", params={"format": "qbo"}, headers=auth)

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/csv")
    assert "attachment" in resp.headers["content-disposition"]
    assert _rows(resp) == [
        ["Date", "Description", "Amount"],
        ["03/02/2026", "Uber (travel)", "-245.00"],
        ["03/14/2026", "Koramangala Coffee House (food)", "-1039.50"],
    ]


def test_qbo_export_day_first_dates(client, auth, add_expense):
    add_expense(date="2026-03-14")
    resp = client.get("/api/expenses/export", params={"format": "qbo", "date_format": "dmy"}, headers=auth)
    assert _rows(resp)[1][0] == "14/03/2026"


def test_qbo_export_rejects_other_formats(client, auth):
    assert client.get("/api/expenses/export", params={"format": "xlsx"}, headers=auth).status_code == 400
    assert client.get("/api/expenses/export", params={"date_format": "ymd"}, headers=auth).status_code == 422


def test_qbo_export_skips_rows_it_cannot_import(client, auth, add_expense):
    add_expense(store_name="Good", date="2026-03-01", total=10.0)
    add_expense(store_name="No date", date="smudged", total=10.0)
    add_expense(store_name="No total", date="2026-03-01", total=None)
    resp = client.get("/api/expenses/export", headers=auth)
    assert [r[1] for r in _rows(resp)[1:]] == ["Good (food)"]
    assert resp.headers["x-skipped-rows"] == "2"


def test_qbo_export_leaves_out_flagged_duplicates_unless_asked(client, auth, add_expense):
    original = add_expense(store_name="Cafe")
    add_expense(store_name="Cafe", duplicate_of=original.id, needs_review=True)
    assert len(_rows(client.get("/api/expenses/export", headers=auth))) == 2
    with_dupes = client.get("/api/expenses/export", params={"include_duplicates": "true"}, headers=auth)
    assert len(_rows(with_dupes)) == 3


def test_qbo_export_neutralises_formula_like_descriptions(client, auth, add_expense):
    add_expense(store_name="=HYPERLINK(\"http://x\")", category=None)
    assert _rows(client.get("/api/expenses/export", headers=auth))[1][1].startswith("'=")


# --- payables ------------------------------------------------------------------------


def _payable(db, user_id, **fields) -> Payable:
    data = {"vendor_name": "Vendor", "invoice_number": "INV-1", "total": 1000.0, "status": "unpaid"}
    data.update(fields)
    p = Payable(user_id=user_id, **data)
    db.add(p)
    db.commit()
    return p


def test_payables_are_listed_soonest_due_first_with_overdue_flag(client, db, user_id, auth):
    _payable(db, user_id, invoice_number="LATER", due_date="2099-01-31")
    _payable(db, user_id, invoice_number="NO-DATE", due_date=None)
    _payable(db, user_id, invoice_number="LATE", due_date="2020-01-31")

    rows = client.get("/api/payables", headers=auth).json()
    assert [r["invoice_number"] for r in rows] == ["LATE", "LATER", "NO-DATE"]
    assert [r["is_overdue"] for r in rows] == [True, False, False]


def test_mark_paid_clears_overdue_and_is_owner_only(client, db, user_id, auth):
    p = _payable(db, user_id, due_date="2020-01-31")
    other = auth_header(make_user(db, "bob@example.com"))

    assert client.post(f"/api/payables/{p.id}/mark-paid", headers=other).status_code == 404
    body = client.post(f"/api/payables/{p.id}/mark-paid", headers=auth).json()
    assert body["status"] == "paid"
    assert body["is_overdue"] is False
    assert body["paid_at"] is not None
    assert client.get("/api/payables", params={"status": "unpaid"}, headers=auth).json() == []


def test_payables_summary(client, db, user_id, auth):
    _payable(db, user_id, total=1000.0, due_date="2020-01-31")
    _payable(db, user_id, total=500.0, due_date="2099-01-31")
    _payable(db, user_id, total=200.0, status="paid")
    assert client.get("/api/payables/summary", headers=auth).json() == {
        "unpaid_count": 2,
        "outstanding": 1500.0,
        "overdue_count": 1,
        "overdue": 1000.0,
    }
