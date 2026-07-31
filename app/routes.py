"""HTTP routes for ExpenseFlow.

One ``APIRouter`` carrying the endpoints from docs/ARCHITECTURE.md §2:
submit an expense, list/read them, and approve/reject. Each endpoint
orchestrates: validate → (on create) convert to base → persist → serialise.

FX conversion is not wired up yet — see the ``TODO(FX)`` in ``create_expense``.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.insights import generate_insight
from app.models import (
    STATUS_APPROVED,
    STATUS_PENDING,
    STATUS_REJECTED,
    Expense,
    utcnow_iso,
)
from app.schemas import ExpenseCreate, ExpenseList, ExpenseOut, RejectRequest

router = APIRouter()


def _get_or_404(db: Session, expense_id: int) -> Expense:
    """Return the expense with ``expense_id`` or raise ``404``."""
    expense = db.get(Expense, expense_id)
    if expense is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Expense not found")
    return expense


@router.get("/health", tags=["ops"])
def health() -> dict[str, str]:
    """Liveness check. No DB or FX dependency — just confirms the app is up."""
    return {"status": "ok"}


@router.post(
    "/expenses",
    response_model=ExpenseOut,
    status_code=status.HTTP_201_CREATED,
    tags=["expenses"],
)
def create_expense(payload: ExpenseCreate, db: Session = Depends(get_db)) -> Expense:
    """Submit an expense.

    Persists a new claim in ``pending`` status and returns the full record.
    The submitted amount is normalised to base currency (INR paise) on write.
    """
    # TODO(FX): fetch the currency->INR rate via app/fx.py, look up the real
    # currency_exponent, and apply the §1 conversion math (round half-up, once).
    # Until then we store the submitted amount unconverted: rate = 1.0, and we
    # assume a 2-dp currency so amount_base_minor == amount_minor.
    fx_rate_micros = 1_000_000
    currency_exponent = 2
    amount_base_minor = payload.amount_minor

    expense = Expense(
        amount_minor=payload.amount_minor,
        currency=payload.currency,
        currency_exponent=currency_exponent,
        amount_base_minor=amount_base_minor,
        fx_rate_micros=fx_rate_micros,
        fx_as_of=utcnow_iso(),
        category=payload.category,
        description=payload.description,
        status=STATUS_PENDING,
    )
    db.add(expense)
    db.commit()
    db.refresh(expense)
    return expense


@router.get("/expenses", response_model=ExpenseList, tags=["expenses"])
def list_expenses(
    db: Session = Depends(get_db),
    status_filter: Literal["pending", "approved", "rejected"] | None = Query(
        default=None, alias="status", description="Filter by lifecycle status."
    ),
    category: str | None = Query(default=None, description="Filter by category."),
) -> ExpenseList:
    """List expenses, most recent first, with optional status/category filters."""
    stmt = select(Expense)
    if status_filter is not None:
        stmt = stmt.where(Expense.status == status_filter)
    if category is not None:
        stmt = stmt.where(Expense.category == category)
    stmt = stmt.order_by(Expense.id.desc())

    rows = db.execute(stmt).scalars().all()
    return ExpenseList(items=[ExpenseOut.model_validate(row) for row in rows])


@router.get("/reports/insights", tags=["reports"])
def expense_insights(db: Session = Depends(get_db)) -> dict[str, str]:
    """Return AI-generated bullet insights about all recorded spending.

    Loads every expense, reduces each to the fields the model needs
    (``amount_base_minor``, ``category``, ``status``), and delegates to
    ``generate_insight``. That helper is best-effort: on any Anthropic API or
    network failure it returns a safe fallback string rather than raising.
    """
    rows = db.execute(select(Expense)).scalars().all()
    expenses = [
        {
            "amount_base_minor": row.amount_base_minor,
            "category": row.category,
            "status": row.status,
        }
        for row in rows
    ]
    return {"insight": generate_insight(expenses)}


@router.get("/expenses/{expense_id}", response_model=ExpenseOut, tags=["expenses"])
def get_expense(expense_id: int, db: Session = Depends(get_db)) -> Expense:
    """Fetch a single expense by id. Returns ``404`` if it does not exist."""
    return _get_or_404(db, expense_id)


@router.post("/expenses/{expense_id}/approve", response_model=ExpenseOut, tags=["expenses"])
def approve_expense(expense_id: int, db: Session = Depends(get_db)) -> Expense:
    """Approve a pending expense.

    ``404`` if missing; ``409`` if the expense is not currently ``pending``.
    """
    expense = _get_or_404(db, expense_id)
    if expense.status != STATUS_PENDING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Expense is {expense.status}, not pending",
        )
    expense.status = STATUS_APPROVED
    expense.decided_at = utcnow_iso()
    db.commit()
    db.refresh(expense)
    return expense


@router.post("/expenses/{expense_id}/reject", response_model=ExpenseOut, tags=["expenses"])
def reject_expense(
    expense_id: int, payload: RejectRequest, db: Session = Depends(get_db)
) -> Expense:
    """Reject a pending expense with a reason.

    ``404`` if missing; ``409`` if not currently ``pending``; ``422`` if the
    reason is empty (enforced by ``RejectRequest``).
    """
    expense = _get_or_404(db, expense_id)
    if expense.status != STATUS_PENDING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Expense is {expense.status}, not pending",
        )
    expense.status = STATUS_REJECTED
    expense.reason = payload.reason
    expense.decided_at = utcnow_iso()
    db.commit()
    db.refresh(expense)
    return expense
