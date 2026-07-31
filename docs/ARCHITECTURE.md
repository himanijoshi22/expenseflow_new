# ExpenseFlow — Architecture

> **Status:** design only, no code yet. PoC per [`CLAUDE.md`](../CLAUDE.md).
> **Scope:** one journey — submit an expense → normalise to base currency (INR) → approve or reject.

## Decisions applied

The three open forks were resolved with the following defaults. Each is a **recommended default**, not a
locked decision — flag any you want changed before implementation.

| Fork | Chosen default | Rationale |
|------|----------------|-----------|
| Approve/reject shape | **Action endpoints** (`POST …/approve`, `POST …/reject`) | Matches the journey verbs; natural place to attach a rejection reason; clearer than overloading `PATCH`. |
| FX call fails at submit | **Fail fast — `502`, no row written** | Every stored row stays fully converted (no half-states). Client retries. Simplest correct behaviour for a PoC. |
| Read endpoints | `GET /expenses/{id}`, `GET /expenses`, `GET /health` **in scope** | Needed to observe the result of submit/approve/reject and to run the app. Not "new features" — they only read state. |

---

## 1. SQLite schema — `expenses` table

One table. Money is stored as **integer minor units** (INR paise for the base amount); the FX rate is stored as a
**scaled integer** so nothing in the money path is ever a float.

| Column | Type | Null | Why it exists |
|--------|------|------|---------------|
| `id` | `INTEGER PRIMARY KEY AUTOINCREMENT` | no | Surrogate key. Used in all `…/{id}` routes. |
| `amount_minor` | `INTEGER` | no | The **submitted** amount, in minor units of `currency`. The system of record for what the user actually claimed. |
| `currency` | `TEXT` (ISO 4217, 3 chars) | no | Currency of `amount_minor`. Kept for audit even after conversion. |
| `currency_exponent` | `INTEGER` | no | Number of minor-unit decimals for `currency` (2 for INR/USD, 0 for JPY, 3 for KWD). Makes the conversion math explicit and defends against edge case #2. |
| `amount_base_minor` | `INTEGER` | no | Amount normalised to **INR paise**, computed once on write. This is what approvals and reporting read. |
| `fx_rate_micros` | `INTEGER` | no | FX rate `currency → INR` × 1,000,000 (fixed-point, 6 dp). Stored so the conversion is reproducible/auditable and never recomputed. Never a float. |
| `fx_as_of` | `TEXT` (UTC ISO-8601) | no | When the rate was fetched. Audit + explains why an old row's base amount differs from today's rate. |
| `category` | `TEXT` | yes | Expense category (travel/meals/…). Free text for the PoC. |
| `description` | `TEXT` | yes | Human note describing the expense. |
| `status` | `TEXT` `CHECK (status IN ('pending','approved','rejected'))` | no, default `'pending'` | Lifecycle state. CHECK constraint keeps it a closed enum at the DB layer. |
| `reason` | `TEXT` | yes | Decision note — primarily the rejection reason. Null while pending. |
| `created_at` | `TEXT` (UTC ISO-8601) | no | Submission time. |
| `decided_at` | `TEXT` (UTC ISO-8601) | yes | When it moved to approved/rejected. Null while pending. |

**Conversion math (integer only), computed on write:**

```
amount_base_minor = round_half_up( amount_minor * fx_rate_micros
                                   * 10^(2 - currency_exponent)   # rescale to INR's 2-dp paise
                                   / 1_000_000 )
```

- `10^(2 - currency_exponent)` reconciles differing minor-unit scales (see edge case #2).
- Rounding is **half-up, once**, at write time. The row is never re-converted afterward, so no drift accumulates.

**Index:** `CREATE INDEX ix_expenses_status ON expenses(status)` — supports the reviewer-queue filter on `GET /expenses?status=`.

---

## 2. Endpoints

All request/response bodies are pydantic v2 models (`app/schemas.py`). Amounts in bodies are integer minor units.

| Method | Path | Request body | Success response | Notes |
|--------|------|--------------|------------------|-------|
| `POST` | `/expenses` | `{ amount_minor:int, currency:str, category?:str, description?:str }` | `201` → full expense object (with `amount_base_minor`, `fx_rate_micros`, `fx_as_of`, `status:"pending"`) | Fetches FX rate via httpx, converts, persists. `502` if FX call fails. |
| `GET` | `/expenses/{id}` | — | `200` → full expense object | `404` if not found. |
| `GET` | `/expenses` | — (query: `?status=pending\|approved\|rejected`, optional) | `200` → `{ items: [expense, …] }` | Reviewer queue. Filter optional. |
| `POST` | `/expenses/{id}/approve` | `{ }` (empty) | `200` → expense with `status:"approved"`, `decided_at` set | `404` if missing; `409` if not currently `pending`. |
| `POST` | `/expenses/{id}/reject` | `{ reason:str }` | `200` → expense with `status:"rejected"`, `reason`, `decided_at` set | `404` if missing; `409` if not currently `pending`; `422` if `reason` empty. |
| `GET` | `/health` | — | `200` → `{ status:"ok" }` | Liveness only; no DB or FX dependency. |

**Canonical expense response object:**

```json
{
  "id": 1,
  "amount_minor": 10000,
  "currency": "USD",
  "currency_exponent": 2,
  "amount_base_minor": 832450,
  "fx_rate_micros": 83245000,
  "fx_as_of": "2026-07-28T09:15:00Z",
  "category": "travel",
  "description": "taxi to airport",
  "status": "pending",
  "reason": null,
  "created_at": "2026-07-28T09:15:00Z",
  "decided_at": null
}
```

**Error shape** (FastAPI default): `{ "detail": "<message>" }` with the status codes above.

---

## 3. File layout

Follows the prescribed layout in `CLAUDE.md`, plus a small number of additions flagged below.

| File | Responsibility |
|------|----------------|
| `app/main.py` | Creates the FastAPI app, loads `.env` via python-dotenv, includes the router, creates tables on startup. Thin entrypoint. |
| `app/db.py` | SQLAlchemy engine (SQLite `expenseflow.db`), `SessionLocal`, `Base`, and a `get_db` dependency. |
| `app/models.py` | SQLAlchemy ORM model `Expense` — the table in §1. |
| `app/schemas.py` | pydantic v2 request/response models: `ExpenseCreate`, `ExpenseOut`, `RejectRequest`, `ExpenseList`. |
| `app/routes.py` | The `APIRouter` with the six endpoints. Endpoint docstrings live here per convention. Orchestrates: validate → (on create) call FX → convert → persist → serialise. |
| **`app/fx.py`** *(addition)* | The external FX rate client (httpx): `get_rate(currency) -> rate_micros`, timeout + error handling, reads the provider URL/key from env. *Kept separate so the external I/O and the httpx client are isolated from route logic and easily mockable in tests. Flag if you'd rather inline this into `routes.py` to keep exactly the five prescribed modules.* |
| **`tests/`** *(addition)* | `test_expenses.py` — the journey end-to-end with the FX client mocked; plus the three edge cases in §4. Required by the pytest convention. |
| **`.env.example`** *(addition)* | Documents required env vars (`FX_API_URL`, `FX_API_KEY`) without committing secrets. |
| **`requirements.txt`** *(addition)* | Pins the already-agreed stack (fastapi, uvicorn, sqlalchemy, httpx, pydantic, python-dotenv, pytest). No new dependencies beyond `CLAUDE.md`. |

---

## 4. The three edge cases most likely to bite us

### A. The external FX provider is slow or down
An outbound network call sits on the critical path of every `POST /expenses`. Left naive it hangs the request or,
worse, persists a row with a missing/zero base amount.
**Handled by:** `app/fx.py` sets an explicit httpx timeout and treats any timeout/non-2xx/malformed response as a
hard failure. `POST /expenses` then returns **`502`** and **writes no row** (the decision above) — so the table never
contains a half-converted expense. Approval/reject and reads have no FX dependency, so an FX outage degrades only new
submissions, not the rest of the journey.

### B. Currencies with a different minor-unit exponent
"Minor units" is not universally ×100. JPY has **0** decimals, KWD/BHD have **3**. Multiplying `amount_minor` by the
rate as if everything were 2-dp silently produces base amounts off by 100× in either direction — a bug that reconciles
to a plausible-looking number, so it slips through.
**Handled by:** `currency_exponent` is stored per row and the conversion explicitly rescales via
`10^(2 - currency_exponent)` to INR's 2-dp paise. Submitting a currency whose exponent we don't know is rejected with
`422` rather than guessed.

### C. Approving/rejecting an expense that isn't pending
Nothing stops a second `approve`, or a `reject` after an `approve` — a double-click or a retry would otherwise flip a
finalised decision or overwrite `decided_at`/`reason`.
**Handled by:** approve/reject are only valid from `status == 'pending'`. Any other current status returns **`409`
Conflict** and leaves the row untouched, making the transitions idempotent-safe against retries. The DB `CHECK`
constraint additionally guarantees `status` can never hold a value outside the three-state enum.

*(Honourable mention: rounding drift. Addressed structurally in §1 — convert once, round half-up, store the result and
the rate, and never re-convert.)*

---

## 5. Verification (once built)

1. **Run:** `python -m uvicorn app.main:app --reload`; check `GET /health` → `200`.
2. **Happy path:** `POST /expenses` (USD) with FX client mocked/live → `201`, inspect `amount_base_minor`; `GET /expenses/{id}`; `POST …/approve` → `200 approved`.
3. **Edge A:** point `FX_API_URL` at an unreachable host → `POST /expenses` returns `502`, `GET /expenses` shows no new row.
4. **Edge B:** submit `currency:"JPY"` → base amount uses exponent 0; submit an unknown currency → `422`.
5. **Edge C:** approve, then approve again → second call `409`; reject after approve → `409`.
6. **Tests:** `python -m pytest -q` covers the journey + A/B/C with the FX client mocked.
