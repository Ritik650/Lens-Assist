import json
from datetime import date, datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_user_id
from app.models.payable import Payable
from app.services.bookkeeping import parse_date

router = APIRouter(prefix="/payables", tags=["payables"])


def _is_overdue(p: Payable, today: date) -> bool:
    due = parse_date(p.due_date)
    return p.status == "unpaid" and due is not None and due < today


def _serialize(p: Payable, today: date) -> dict:
    return {
        "id": p.id,
        "scan_id": p.scan_id,
        "vendor_name": p.vendor_name,
        "vendor_tax_id": p.vendor_tax_id,
        "invoice_number": p.invoice_number,
        "invoice_date": p.invoice_date,
        "due_date": p.due_date,
        "currency": p.currency,
        "subtotal": p.subtotal,
        "tax_total": p.tax_total,
        "tax_breakdown": json.loads(p.tax_breakdown or "[]"),
        "total": p.total,
        "line_items": json.loads(p.line_items or "[]"),
        "status": p.status,
        "is_overdue": _is_overdue(p, today),
        "needs_review": bool(p.needs_review),
        "review_reason": p.review_reason,
        "duplicate_of": p.duplicate_of,
        "paid_at": p.paid_at,
        "created_at": p.created_at,
    }


@router.get("")
def list_payables(
    status: Optional[str] = Query(None, pattern="^(unpaid|paid)$"),
    user_id: str = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    """Vendor invoices captured in invoice mode, soonest due first."""
    query = db.query(Payable).filter(Payable.user_id == user_id)
    if status:
        query = query.filter(Payable.status == status)
    rows = sorted(query.all(), key=lambda p: (p.due_date is None, p.due_date or ""))
    today = date.today()
    return [_serialize(p, today) for p in rows]


@router.get("/summary")
def payables_summary(
    user_id: str = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    today = date.today()
    unpaid = db.query(Payable).filter(Payable.user_id == user_id, Payable.status == "unpaid").all()
    overdue = [p for p in unpaid if _is_overdue(p, today)]
    return {
        "unpaid_count": len(unpaid),
        "outstanding": sum(p.total or 0 for p in unpaid),
        "overdue_count": len(overdue),
        "overdue": sum(p.total or 0 for p in overdue),
    }


@router.post("/{payable_id}/mark-paid")
def mark_paid(
    payable_id: str,
    user_id: str = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    payable = db.query(Payable).filter(Payable.id == payable_id, Payable.user_id == user_id).first()
    if not payable:
        raise HTTPException(status_code=404, detail="Payable not found")
    payable.status = "paid"
    payable.paid_at = datetime.utcnow()
    db.commit()
    db.refresh(payable)
    return _serialize(payable, date.today())
