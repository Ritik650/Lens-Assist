import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_user_id
from app.models.scan import Expense
from app.services import bookkeeping

router = APIRouter(prefix="/expenses", tags=["expenses"])


def _filtered(db: Session, user_id: str, month: Optional[str], category: Optional[str]):
    query = db.query(Expense).filter(Expense.user_id == user_id)
    if month:
        # Dates are stored as ISO strings, so "2026-03" matches every day in March.
        query = query.filter(Expense.date.like(f"{month}%"))
    if category:
        query = query.filter(Expense.category == category)
    return query


def _serialize(e: Expense) -> dict:
    return {
        "id": e.id,
        "store_name": e.store_name,
        "date": e.date,
        "total": e.total,
        "tax": e.tax,
        "discount": e.discount,
        "currency": e.currency,
        "category": e.category,
        "items": json.loads(e.items or "[]"),
        "needs_review": bool(e.needs_review),
        "review_reason": e.review_reason,
        "duplicate_of": e.duplicate_of,
        "created_at": e.created_at,
    }


@router.get("")
def list_expenses(
    month: Optional[str] = None,
    category: Optional[str] = None,
    user_id: str = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    expenses = _filtered(db, user_id, month, category).order_by(Expense.created_at.desc()).all()
    return [_serialize(e) for e in expenses]


@router.get("/summary")
def expense_summary(
    user_id: str = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    expenses = db.query(Expense).filter(Expense.user_id == user_id).all()
    totals = {}
    for e in expenses:
        cat = e.category or "other"
        totals[cat] = totals.get(cat, 0) + (e.total or 0)
    return {
        "by_category": totals,
        "total": sum(totals.values()),
        "needs_review": sum(1 for e in expenses if e.needs_review),
    }


@router.get("/export")
def export_expenses(
    format: str = Query("qbo", description="Export layout. Only 'qbo' (QuickBooks Online) is supported."),
    month: Optional[str] = None,
    category: Optional[str] = None,
    date_format: str = Query("mdy", pattern="^(mdy|dmy)$", description="mdy = MM/DD/YYYY, dmy = DD/MM/YYYY"),
    include_duplicates: bool = False,
    user_id: str = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    """CSV in the 3-column Date, Description, Amount layout that QuickBooks Online accepts
    for bank transaction import (Banking > Upload transactions). Expenses are exported as
    negative amounts. Rows flagged as duplicates are left out unless include_duplicates=true."""
    if format != "qbo":
        raise HTTPException(status_code=400, detail="Unsupported format. Use format=qbo.")

    query = _filtered(db, user_id, month, category)
    if not include_duplicates:
        query = query.filter(Expense.duplicate_of.is_(None))
    expenses = query.order_by(Expense.date, Expense.created_at).all()

    body, skipped = bookkeeping.qbo_csv(expenses, date_format)
    return Response(
        content=body,
        media_type="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="lensassist-expenses-qbo.csv"',
            # Rows without a readable date or total can't be imported, so they're skipped.
            "X-Skipped-Rows": str(skipped),
        },
    )
