"""SQLAlchemy ORM models for ExpenseFlow.

One table — ``expenses`` — matching the schema in docs/ARCHITECTURE.md §1.
Money is stored as integer minor units (paise for the base amount); the FX
rate is a scaled integer. Timestamps are UTC ISO-8601 strings.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

# The three legal lifecycle states. Kept here so routes/schemas can import a
# single source of truth instead of re-typing the strings.
STATUS_PENDING: str = "pending"
STATUS_APPROVED: str = "approved"
STATUS_REJECTED: str = "rejected"
STATUSES: tuple[str, str, str] = (STATUS_PENDING, STATUS_APPROVED, STATUS_REJECTED)


def utcnow_iso() -> str:
    """Return the current UTC time as an ISO-8601 string (``...Z``)."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class Expense(Base):
    """An expense claim, normalised to base currency (INR) on write."""

    __tablename__ = "expenses"

    # Enforce the status enum at the DB layer (CHECK), and index status to
    # support the reviewer-queue filter on GET /expenses?status=.
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected')",
            name="ck_expenses_status",
        ),
        Index("ix_expenses_status", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # Submitted amount, in minor units of `currency`. System of record.
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    # Minor-unit decimals for `currency` (2 for INR/USD, 0 for JPY, 3 for KWD).
    currency_exponent: Mapped[int] = mapped_column(Integer, nullable=False)

    # Amount normalised to INR paise, computed once on write.
    amount_base_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    # FX rate currency -> INR, x 1_000_000 (fixed-point, 6 dp). Never a float.
    fx_rate_micros: Mapped[int] = mapped_column(Integer, nullable=False)
    fx_as_of: Mapped[str] = mapped_column(String, nullable=False)

    category: Mapped[str | None] = mapped_column(String, nullable=True)
    description: Mapped[str | None] = mapped_column(String, nullable=True)

    status: Mapped[str] = mapped_column(
        String, nullable=False, default=STATUS_PENDING, server_default=STATUS_PENDING
    )
    # Decision note — primarily the rejection reason. Null while pending.
    reason: Mapped[str | None] = mapped_column(String, nullable=True)

    created_at: Mapped[str] = mapped_column(String, nullable=False, default=utcnow_iso)
    # Set when the expense moves to approved/rejected. Null while pending.
    decided_at: Mapped[str | None] = mapped_column(String, nullable=True)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"<Expense id={self.id} amount_minor={self.amount_minor} "
            f"{self.currency} status={self.status!r}>"
        )
