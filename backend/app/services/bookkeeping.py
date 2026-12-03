"""Bookkeeping rules applied after Claude has read a receipt or invoice.

Claude does the reading. Everything here is deterministic, so it can be tested without
calling the API: category clean-up, the line-items-vs-total check, duplicate detection,
date parsing and the QuickBooks CSV export.
"""

import csv
import io
import json
import re
from datetime import date, datetime
from typing import Any, Iterable, Optional

from sqlalchemy.orm import Session

from app.models.payable import Payable
from app.models.scan import Expense

EXPENSE_CATEGORIES = ("food", "travel", "office supplies", "utilities", "software", "other")

# Line amounts are printed rounded, and Indian bills often add a "round off" line of up
# to ±0.50, so allow that much slack before flagging a receipt for review.
TOTAL_TOLERANCE = 0.50

# Claude is asked for ISO dates; the rest are fallbacks for what it copies verbatim.
# Day-first formats come before month-first ones because most receipts here are Indian.
_DATE_FORMATS = (
    "%Y-%m-%d",
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%d.%m.%Y",
    "%Y/%m/%d",
    "%d/%m/%y",
    "%d-%m-%y",
    "%d %b %Y",
    "%d %B %Y",
    "%b %d, %Y",
    "%B %d, %Y",
)

QBO_DATE_FORMATS = {"mdy": "%m/%d/%Y", "dmy": "%d/%m/%Y"}

_NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


# --- parsing helpers ---------------------------------------------------------------


def normalize_category(value: Any) -> str:
    """Map Claude's category onto the fixed list; anything unrecognised becomes "other"."""
    if not isinstance(value, str):
        return "other"
    cleaned = re.sub(r"[\s_\-]+", " ", value).strip().lower()
    return cleaned if cleaned in EXPENSE_CATEGORIES else "other"


def to_amount(value: Any) -> Optional[float]:
    """Parse 99, 99.5, "1,234.50" or "Rs. 99" into a float. None when there is no number."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        match = _NUMBER.search(value)
        if match:
            return float(match.group().replace(",", ""))
    return None


def parse_date(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def normalize_date(value: Any) -> Optional[str]:
    """ISO date when parseable; otherwise keep the original text so nothing is lost."""
    parsed = parse_date(value)
    if parsed:
        return parsed.isoformat()
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _clean_name(name: Optional[str]) -> str:
    return re.sub(r"\s+", " ", name or "").strip().lower()


def _dict_rows(value: Any) -> list:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


# --- checks ------------------------------------------------------------------------


def check_total(
    line_amounts: Iterable[Any],
    total: Any,
    tax: Any = None,
    discount: Any = None,
    tolerance: float = TOTAL_TOLERANCE,
) -> Optional[str]:
    """Return why a document doesn't add up, or None when line items + tax - discount = total."""
    total_value = to_amount(total)
    if total_value is None:
        return "total missing"
    amounts = [to_amount(a) for a in line_amounts]
    if not amounts:
        return "no line items to check the total against"
    if any(a is None for a in amounts):
        return "a line item has no amount"
    expected = sum(amounts) + (to_amount(tax) or 0.0) - abs(to_amount(discount) or 0.0)
    diff = round(total_value - expected, 2)
    if abs(diff) > tolerance:
        return (
            f"line items + tax - discount = {expected:.2f} but total is {total_value:.2f} "
            f"(off by {diff:+.2f})"
        )
    return None


def find_duplicate_expense(
    db: Session, user_id: str, store_name: Optional[str], date_str: Optional[str], total: Optional[float]
) -> Optional[Expense]:
    """An earlier expense with the same store, date and total, if there is one."""
    if not store_name or not date_str or total is None:
        return None
    key = _clean_name(store_name)
    candidates = (
        db.query(Expense)
        .filter(Expense.user_id == user_id, Expense.date == date_str)
        .order_by(Expense.created_at)
        .all()
    )
    for e in candidates:
        if _clean_name(e.store_name) == key and e.total is not None and abs(e.total - total) < 0.005:
            return e
    return None


def find_duplicate_payable(
    db: Session, user_id: str, vendor_name: Optional[str], invoice_number: Optional[str]
) -> Optional[Payable]:
    """An earlier payable from the same vendor with the same invoice number."""
    if not vendor_name or not invoice_number:
        return None
    vendor_key = _clean_name(vendor_name)
    number_key = _clean_name(invoice_number)
    candidates = (
        db.query(Payable).filter(Payable.user_id == user_id).order_by(Payable.created_at).all()
    )
    for p in candidates:
        if _clean_name(p.vendor_name) == vendor_key and _clean_name(p.invoice_number) == number_key:
            return p
    return None


# --- saving --------------------------------------------------------------------------


def save_receipt(db: Session, user_id: str, scan_id: Optional[str], receipt: dict) -> dict:
    items = _dict_rows(receipt.get("items"))
    total = to_amount(receipt.get("total"))
    tax = to_amount(receipt.get("tax"))
    discount = to_amount(receipt.get("discount"))
    date_str = normalize_date(receipt.get("date"))
    store = (receipt.get("store_name") or "").strip() or None

    reasons = []
    mismatch = check_total([i.get("price") for i in items], total, tax, discount)
    if mismatch:
        reasons.append(mismatch)
    duplicate = find_duplicate_expense(db, user_id, store, date_str, total)
    if duplicate:
        reasons.append(f"possible duplicate of expense {duplicate.id}")

    expense = Expense(
        user_id=user_id,
        scan_id=scan_id,
        store_name=store,
        date=date_str,
        total=total,
        tax=tax,
        discount=discount,
        currency=receipt.get("currency") or "INR",
        category=normalize_category(receipt.get("category")),
        items=json.dumps(items),
        needs_review=bool(reasons),
        review_reason="; ".join(reasons) or None,
        duplicate_of=duplicate.id if duplicate else None,
    )
    db.add(expense)
    db.commit()
    db.refresh(expense)
    return expense_record(expense)


def save_invoice(db: Session, user_id: str, scan_id: Optional[str], invoice: dict) -> dict:
    line_items = _dict_rows(invoice.get("line_items"))
    tax_breakdown = _dict_rows(invoice.get("tax_breakdown"))
    total = to_amount(invoice.get("total"))
    tax_total = to_amount(invoice.get("tax_total"))
    if tax_total is None and tax_breakdown:
        tax_total = sum(to_amount(t.get("amount")) or 0.0 for t in tax_breakdown)
    vendor = (invoice.get("vendor_name") or "").strip() or None
    number = (str(invoice.get("invoice_number") or "")).strip() or None

    reasons = []
    mismatch = check_total([li.get("amount") for li in line_items], total, tax_total, invoice.get("discount"))
    if mismatch:
        reasons.append(mismatch)
    if not number:
        reasons.append("invoice number missing")
    duplicate = find_duplicate_payable(db, user_id, vendor, number)
    if duplicate:
        reasons.append(f"possible duplicate of payable {duplicate.id}")

    payable = Payable(
        user_id=user_id,
        scan_id=scan_id,
        vendor_name=vendor,
        vendor_tax_id=invoice.get("vendor_tax_id"),
        invoice_number=number,
        invoice_date=normalize_date(invoice.get("invoice_date")),
        due_date=normalize_date(invoice.get("due_date")),
        currency=invoice.get("currency") or "INR",
        subtotal=to_amount(invoice.get("subtotal")),
        tax_total=tax_total,
        tax_breakdown=json.dumps(tax_breakdown),
        total=total,
        line_items=json.dumps(line_items),
        needs_review=bool(reasons),
        review_reason="; ".join(reasons) or None,
        duplicate_of=duplicate.id if duplicate else None,
    )
    db.add(payable)
    db.commit()
    db.refresh(payable)
    return payable_record(payable)


def expense_record(e: Expense) -> dict:
    return {
        "record_type": "expense",
        "id": e.id,
        "category": e.category,
        "needs_review": bool(e.needs_review),
        "review_reason": e.review_reason,
        "duplicate_of": e.duplicate_of,
    }


def payable_record(p: Payable) -> dict:
    return {
        "record_type": "payable",
        "id": p.id,
        "status": p.status,
        "due_date": p.due_date,
        "needs_review": bool(p.needs_review),
        "review_reason": p.review_reason,
        "duplicate_of": p.duplicate_of,
    }


def record_for_scan(db: Session, scan_id: str) -> Optional[dict]:
    """The expense or payable a scan created, so the app can show review warnings."""
    expense = db.query(Expense).filter(Expense.scan_id == scan_id).first()
    if expense:
        return expense_record(expense)
    payable = db.query(Payable).filter(Payable.scan_id == scan_id).first()
    if payable:
        return payable_record(payable)
    return None


# --- export --------------------------------------------------------------------------


def _qbo_description(e: Expense) -> str:
    text = e.store_name or "Receipt"
    if e.category:
        text = f"{text} ({e.category})"
    text = " ".join(text.split())
    # Stop spreadsheet apps from treating an OCR'd store name as a formula.
    if text[:1] in ("=", "+", "-", "@"):
        text = "'" + text
    return text


def qbo_csv(expenses: Iterable[Expense], date_format: str = "mdy") -> tuple[str, int]:
    """Build the 3-column CSV (Date, Description, Amount) that QuickBooks Online imports
    as bank transactions. Money out is negative. Returns (csv_text, rows_skipped)."""
    fmt = QBO_DATE_FORMATS[date_format]
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Date", "Description", "Amount"])
    skipped = 0
    for e in expenses:
        parsed = parse_date(e.date)
        if parsed is None or e.total is None:
            skipped += 1
            continue
        amount = -e.total if e.total else 0.0
        writer.writerow([parsed.strftime(fmt), _qbo_description(e), f"{amount:.2f}"])
    return buffer.getvalue(), skipped
