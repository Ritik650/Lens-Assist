"""GET /api/expenses and GET /api/expenses/summary."""

import json

from tests.conftest import auth_header, make_user


def test_expenses_require_a_token(client):
    assert client.get("/api/expenses").status_code == 403
    assert client.get("/api/expenses", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_list_is_empty_for_new_user(client, auth):
    resp = client.get("/api/expenses", headers=auth)
    assert resp.status_code == 200
    assert resp.json() == []


def test_list_returns_fields_with_items_parsed(client, auth, add_expense):
    add_expense(
        store_name="Koramangala Coffee House",
        total=1039.5,
        tax=49.5,
        currency="INR",
        items=json.dumps([{"name": "Cappuccino", "quantity": 2, "price": 440.0}]),
        needs_review=True,
        review_reason="total missing",
    )
    [row] = client.get("/api/expenses", headers=auth).json()
    assert row["store_name"] == "Koramangala Coffee House"
    assert row["total"] == 1039.5
    assert row["tax"] == 49.5
    assert row["items"] == [{"name": "Cappuccino", "quantity": 2, "price": 440.0}]
    assert row["needs_review"] is True
    assert row["review_reason"] == "total missing"
    assert row["duplicate_of"] is None


def test_list_filters_by_month(client, auth, add_expense):
    add_expense(store_name="March", date="2026-03-20")
    add_expense(store_name="April", date="2026-04-02")
    rows = client.get("/api/expenses", params={"month": "2026-03"}, headers=auth).json()
    assert [r["store_name"] for r in rows] == ["March"]


def test_list_filters_by_category(client, auth, add_expense):
    add_expense(store_name="Uber", category="travel")
    add_expense(store_name="Cafe", category="food")
    rows = client.get("/api/expenses", params={"category": "travel"}, headers=auth).json()
    assert [r["store_name"] for r in rows] == ["Uber"]


def test_list_only_shows_the_callers_expenses(client, db, auth, add_expense):
    bob = make_user(db, "bob@example.com")
    add_expense(store_name="Mine")
    add_expense(owner=bob, store_name="Bob's")
    assert [r["store_name"] for r in client.get("/api/expenses", headers=auth).json()] == ["Mine"]
    assert [r["store_name"] for r in client.get("/api/expenses", headers=auth_header(bob)).json()] == ["Bob's"]


def test_summary_totals_by_category(client, auth, add_expense):
    add_expense(category="food", total=120.0)
    add_expense(category="food", total=80.0)
    add_expense(category="travel", total=450.0)
    add_expense(category=None, total=50.0)
    add_expense(category="software", total=None)
    body = client.get("/api/expenses/summary", headers=auth).json()
    assert body["by_category"] == {"food": 200.0, "travel": 450.0, "other": 50.0, "software": 0}
    assert body["total"] == 700.0


def test_summary_counts_expenses_needing_review(client, auth, add_expense):
    add_expense(needs_review=True)
    add_expense(needs_review=False)
    assert client.get("/api/expenses/summary", headers=auth).json()["needs_review"] == 1


def test_summary_is_zero_for_new_user(client, auth):
    assert client.get("/api/expenses/summary", headers=auth).json() == {
        "by_category": {},
        "total": 0,
        "needs_review": 0,
    }
