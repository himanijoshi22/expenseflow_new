# 1. Money as integer minor units

Date: 2026-07-31

## Status

Accepted.

## Context

ExpenseFlow records monetary amounts: the amount a user submits (in its own
currency) and the amount normalised to the INR base currency. These values are
compared, summed, and stored, and they must reconcile exactly — a rounding error
in an expense system is a correctness bug, not a cosmetic one.

Money has two properties that make the naive representation dangerous:

- **Binary floating point cannot represent most decimal fractions exactly.**
  `0.1 + 0.2 != 0.3` in IEEE-754. Accumulated over many rows this drifts.
- **"Minor units" are not universally ×100.** INR and USD have 2 decimal places,
  JPY has 0, KWD/BHD have 3. A representation that assumes cents silently
  produces amounts off by 100× for other currencies.

We also fetch an FX rate to convert to base currency, so the representation has
to carry the rate through the conversion math without introducing float error.

## Decision

Store and move all money as **integer minor units**, never as a float.

- `amount_minor` — the submitted amount, in the minor unit of its `currency`.
- `amount_base_minor` — the amount normalised to **INR paise** (INR's minor
  unit), computed once on write.
- `currency_exponent` — the number of minor-unit decimals for the currency
  (2 for INR/USD, 0 for JPY, 3 for KWD), stored per row so the scale is explicit.
- `fx_rate_micros` — the FX rate `currency → INR` as a **scaled integer**
  (rate × 1,000,000, i.e. fixed-point 6 dp), so even the rate is never a float.

Conversion is integer-only, rounded **half-up exactly once** at write time, and
the result plus the rate are stored and never recomputed (see
[ARCHITECTURE.md §1](../ARCHITECTURE.md)):

```
amount_base_minor = round_half_up( amount_minor * fx_rate_micros
                                   * 10^(2 - currency_exponent)
                                   / 1_000_000 )
```

API request/response bodies also carry amounts as integer minor units, so no
float ever enters the money path — not on the wire, not in the DB.

> Implementation note: FX is not yet wired up in code (`TODO(FX)` in
> `app/routes.py`); the integer representation and schema described here are in
> place, but the rate is currently hardcoded to 1.0. This ADR records the
> decision; the FX call is pending.

## Alternatives considered

- **Floating-point (`float` / SQLite `REAL`).** Simplest to write, but
  accumulates representation error and rounds unpredictably. Rejected: unfit for
  money.
- **`Decimal` / SQLite `NUMERIC`.** Exact decimal arithmetic and ergonomic. But
  SQLite has no true fixed-precision decimal type (it stores `NUMERIC` as
  `REAL`/`INTEGER` under the hood), Decimals cross the ORM/JSON boundary as
  strings or floats, and it still doesn't force us to confront differing
  minor-unit exponents. More moving parts for a PoC without removing the
  exponent problem.
- **A money library (e.g. `py-moneyed`).** Correct and expressive, but adds a
  dependency (which `CLAUDE.md` restricts) and more abstraction than a
  single-table PoC needs.

## Consequences

**Positive**

- No floating-point drift anywhere in the money path; sums and comparisons are
  exact.
- Differing minor-unit scales are handled explicitly via `currency_exponent`
  rather than assumed, defending against the 100×-off class of bug.
- Conversions are reproducible and auditable: the rate (`fx_rate_micros`) and
  its timestamp (`fx_as_of`) are stored, and the row is never re-converted, so
  no drift is introduced after write.
- Portable across SQLite, JSON, and pydantic — integers survive every boundary
  unchanged.

**Negative / trade-offs**

- Amounts are **not human-readable** as stored (`1250` means 12.50 for a 2-dp
  currency). Any UI or report must format them for display (the Streamlit UI
  divides by 100).
- Every caller must know that API amounts are minor units; sending `12.50`
  instead of `1250` is a silent 100× error the type system won't catch.
- Correct conversion depends on knowing each currency's exponent; an unknown
  currency must be rejected rather than guessed.
