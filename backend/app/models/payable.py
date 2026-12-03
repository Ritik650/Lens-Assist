import uuid
from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, String, Text

from app.database import Base


class Payable(Base):
    """A vendor invoice captured in invoice mode: money the business owes."""

    __tablename__ = "payables"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    scan_id = Column(String, ForeignKey("scans.id"), nullable=True)
    vendor_name = Column(String, nullable=True)
    vendor_tax_id = Column(String, nullable=True)      # GSTIN / VAT number
    invoice_number = Column(String, nullable=True)
    invoice_date = Column(String, nullable=True)       # ISO date when parseable
    due_date = Column(String, nullable=True)
    currency = Column(String, default="INR")
    subtotal = Column(Float, nullable=True)
    tax_total = Column(Float, nullable=True)
    tax_breakdown = Column(Text, default="[]")         # [{type, rate_percent, amount}]
    total = Column(Float, nullable=True)
    line_items = Column(Text, default="[]")            # [{description, quantity, unit_price, amount}]
    status = Column(String, default="unpaid", nullable=False)  # unpaid | paid
    needs_review = Column(Boolean, default=False, nullable=False)
    review_reason = Column(Text, nullable=True)
    duplicate_of = Column(String, ForeignKey("payables.id"), nullable=True)
    paid_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
