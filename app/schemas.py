"""Pydantic v2 request/response models for ExpenseFlow.

``ExpenseCreate`` is the write payload; ``ExpenseOut`` mirrors the ORM
``Expense`` row (see app/models.py) and is populated straight from it via
``from_attributes``. Money is always integer minor units — never a float.
"""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator

from app.models import STATUSES

# Free-text fields (description, reason) can carry PII a reviewer shouldn't see.
# Mask on output only — the stored row is untouched.
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# A run of 9+ digits (optionally +-prefixed and separated by spaces/hyphens),
# e.g. "8888888888" or "+91 88888-88888". Amounts live in their own integer
# fields, so this never touches monetary values.
_PHONE_RE = re.compile(r"\+?\d(?:[\d\s-]{7,})\d")


def _mask_pii(text: str | None) -> str | None:
    """Redact emails and phone numbers from free-text; pass ``None`` through."""
    if text is None:
        return None
    masked = _EMAIL_RE.sub("[redacted-email]", text)
    masked = _PHONE_RE.sub("[redacted-phone]", masked)
    return masked


class ExpenseCreate(BaseModel):
    """Payload to submit a new expense claim."""

    description: str | None = Field(
        default=None, description="Free-text description of the expense."
    )
    amount_minor: int = Field(
        ..., gt=0, description="Submitted amount in minor units of `currency` (must be positive)."
    )
    currency: str = Field(
        ..., description="ISO-4217 currency code, 3 letters (e.g. USD, INR)."
    )
    category: str | None = Field(
        default=None, description="Optional spend category."
    )
    submitted_by: str = Field(
        ..., min_length=1, description="Identifier of the person submitting the claim."
    )

    @field_validator("currency")
    @classmethod
    def _normalise_currency(cls, value: str) -> str:
        """Require a 3-letter alphabetic code; store it upper-cased."""
        code = value.strip().upper()
        if len(code) != 3 or not code.isalpha():
            raise ValueError("currency must be a 3-letter ISO-4217 code")
        return code


class ExpenseOut(BaseModel):
    """Full expense record as returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    amount_minor: int
    currency: str
    currency_exponent: int
    amount_base_minor: int
    fx_rate_micros: int
    fx_as_of: str
    category: str | None
    description: str | None
    status: str
    reason: str | None
    created_at: str
    decided_at: str | None

    @field_validator("status")
    @classmethod
    def _known_status(cls, value: str) -> str:
        """Guard against serialising a lifecycle state the API doesn't define."""
        if value not in STATUSES:
            raise ValueError(f"status must be one of {STATUSES}")
        return value

    @field_serializer("description", "reason")
    def _mask_free_text(self, value: str | None) -> str | None:
        """Redact emails/phone numbers from free-text fields on the way out."""
        return _mask_pii(value)


class RejectRequest(BaseModel):
    """Body for ``POST /expenses/{id}/reject`` — the rejection reason."""

    reason: str = Field(
        ..., min_length=1, description="Why the expense was rejected (must be non-empty)."
    )

    @field_validator("reason")
    @classmethod
    def _non_blank(cls, value: str) -> str:
        """Reject whitespace-only reasons — an empty reason is a 422 per §2."""
        reason = value.strip()
        if not reason:
            raise ValueError("reason must not be blank")
        return reason


class ExpenseList(BaseModel):
    """Response envelope for ``GET /expenses`` — the reviewer queue."""

    items: list[ExpenseOut]
