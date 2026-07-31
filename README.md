# ExpenseFlow API

A small expense submission and approval API. **This is a proof of concept, not
production software.**

One user journey: submit an expense, normalise it to a base currency (INR),
then approve or reject it. An optional endpoint asks Claude for short spending
insights across all recorded expenses.

## What it does

- **Submit** an expense claim (amount, currency, category, description). It is
  stored in `pending` status.
- **Normalise to base currency** on write. The base currency is INR and money
  is stored as integer **minor units** (paise), never as a float.
  > ⚠️ FX conversion is not wired up yet (`TODO(FX)` in `app/routes.py`). Until
  > it is, the submitted amount is stored unconverted: the rate is fixed at
  > `1.0`, a 2-decimal currency is assumed, and `amount_base_minor` equals the
  > submitted `amount_minor`.
- **List / read** expenses, with optional filters by status and category.
- **Approve / reject** a pending expense (rejection requires a reason).
- **Insights**: `GET /reports/insights` summarises all expenses and asks Claude
  for three short bullet observations. Best-effort — on any error (including a
  missing API key) it returns a safe fallback string instead of failing.

## Stack

- Python 3.12
- FastAPI + Uvicorn
- SQLAlchemy 2 ORM on SQLite (file: `expenseflow.db`)
- pydantic v2 for request/response models
- httpx (used by the optional Streamlit UI and available for the FX call)
- anthropic SDK for the insights endpoint
- python-dotenv for configuration
- pytest for tests

### Layout

```
app/
  main.py      # FastAPI app: loads .env, wires the router, creates tables, serves /docs
  db.py        # SQLAlchemy engine/session, get_db dependency, init_db
  models.py    # ORM model: the single `expenses` table
  schemas.py   # pydantic request/response models (+ PII masking on output)
  routes.py    # all HTTP endpoints
  insights.py  # Anthropic-backed spending insights (best-effort)
  static/      # vendored Swagger UI assets (so /docs works without a CDN)
ui/app.py      # optional Streamlit front-end (talks to the API over HTTP)
docs/ARCHITECTURE.md
scripts/
```

## Setup (Windows)

Requires Python 3.12 on `PATH` (the `py` launcher ships with the official
installer).

```bat
:: from the project root
py -3.12 -m venv .venv
.venv\Scripts\activate

:: upgrade pip, then install dependencies
python -m pip install --upgrade pip
python -m pip install fastapi uvicorn[standard] sqlalchemy httpx pydantic python-dotenv anthropic pytest
```

> There is no `requirements.txt` in the repo yet, so the dependencies are listed
> explicitly above. On PowerShell, activate with `.venv\Scripts\Activate.ps1`
> instead of the `.bat` form.

To leave the environment later, run `deactivate`.

## Configure `.env`

Configuration is read from a `.env` file in the project root (loaded via
python-dotenv at startup). **Never hardcode secrets** — keep them here, and keep
`.env` out of version control.

```dotenv
# Required only for GET /reports/insights. Without it, that endpoint returns a
# safe fallback message; every other endpoint works fine.
ANTHROPIC_API_KEY=sk-ant-...

# Optional. Overrides the SQLite database location. Defaults to the file below.
# DATABASE_URL=sqlite:///./expenseflow.db

# Optional. Only needed behind a TLS-inspecting proxy, so the Anthropic SDK
# trusts the proxy's root CA when calling the insights API.
# SSL_CERT_FILE=/path/to/ca-bundle.pem
# REQUESTS_CA_BUNDLE=/path/to/ca-bundle.pem
```

The SQLite database file is created automatically on first run — no migrations.

## Run the server

```bat
python -m uvicorn app.main:app --reload
```

The API listens on `http://127.0.0.1:8000` by default.

- Interactive docs (Swagger UI, served from vendored assets): `/docs`
- OpenAPI schema: `/openapi.json`

## Run the tests

```bat
python -m pytest -q
```

> Note: no test suite is committed yet — this command is the intended entry
> point, but it currently collects zero tests.

## Endpoint reference

Base URL: `http://127.0.0.1:8000`. All request/response bodies are JSON.

### Money and field notes

- **Amounts are integer minor units.** `amount_minor` is in the minor unit of
  its `currency` (e.g. `1250` = 12.50 for a 2-decimal currency).
  `amount_base_minor` is in INR paise.
- `currency` is a 3-letter ISO-4217 code; it is validated and upper-cased.
- On output, `description` and `reason` are **PII-masked** — emails and phone
  numbers are replaced with `[redacted-email]` / `[redacted-phone]`. The stored
  value is not changed.

### `GET /health`

Liveness check. No database or FX dependency.

- **200** → `{"status": "ok"}`

### `POST /expenses`

Submit a new expense. Created in `pending` status.

Request body (`ExpenseCreate`):

| Field          | Type            | Required | Notes                                             |
| -------------- | --------------- | -------- | ------------------------------------------------- |
| `amount_minor` | integer         | yes      | Minor units of `currency`; must be `> 0`.         |
| `currency`     | string          | yes      | 3-letter ISO-4217 code (validated, upper-cased).  |
| `submitted_by` | string          | yes      | Non-empty. Identifies the submitter.              |
| `category`     | string \| null  | no       | Optional spend category.                          |
| `description`  | string \| null  | no       | Optional free text.                               |

> `submitted_by` is required by the request schema but is **not persisted** in
> the current PoC — it is validated then dropped.

```bash
curl -X POST http://127.0.0.1:8000/expenses \
  -H "Content-Type: application/json" \
  -d '{"amount_minor": 1250, "currency": "USD", "category": "meals",
       "description": "Team lunch", "submitted_by": "alice"}'
```

- **201** → an `ExpenseOut` object (see below).
- **422** → validation error (e.g. `amount_minor <= 0`, bad currency code,
  empty `submitted_by`).

### `GET /expenses`

List expenses, most recent first.

Query parameters (both optional):

| Param      | Type   | Notes                                             |
| ---------- | ------ | ------------------------------------------------- |
| `status`   | string | One of `pending`, `approved`, `rejected`.         |
| `category` | string | Exact-match category filter.                      |

- **200** → `{"items": [ExpenseOut, ...]}`
- **422** → invalid `status` value.

### `GET /expenses/{expense_id}`

Fetch a single expense by id.

- **200** → an `ExpenseOut` object.
- **404** → `{"detail": "Expense not found"}`.

### `POST /expenses/{expense_id}/approve`

Approve a pending expense. Sets `status = approved` and stamps `decided_at`.

- **200** → the updated `ExpenseOut`.
- **404** → expense does not exist.
- **409** → expense is not currently `pending`
  (`{"detail": "Expense is <status>, not pending"}`).

### `POST /expenses/{expense_id}/reject`

Reject a pending expense with a reason. Sets `status = rejected`, stores the
reason, and stamps `decided_at`.

Request body (`RejectRequest`):

| Field    | Type   | Required | Notes                        |
| -------- | ------ | -------- | ---------------------------- |
| `reason` | string | yes      | Must be non-blank.           |

```bash
curl -X POST http://127.0.0.1:8000/expenses/1/reject \
  -H "Content-Type: application/json" \
  -d '{"reason": "Missing receipt"}'
```

- **200** → the updated `ExpenseOut`.
- **404** → expense does not exist.
- **409** → expense is not currently `pending`.
- **422** → blank/empty `reason`.

### `GET /reports/insights`

AI-generated spending insights across **all** expenses. Best-effort: never
raises. Returns a fallback string if there are no expenses, if
`ANTHROPIC_API_KEY` is unset, or if the Anthropic call fails.

- **200** → `{"insight": "<free text — a short summary and three bullets>"}`

### The `ExpenseOut` object

Returned by the create, get, list (inside `items`), approve, and reject
endpoints.

| Field               | Type            | Notes                                             |
| ------------------- | --------------- | ------------------------------------------------- |
| `id`                | integer         | Primary key.                                      |
| `amount_minor`      | integer         | Submitted amount, minor units of `currency`.      |
| `currency`          | string          | 3-letter code.                                    |
| `currency_exponent` | integer         | Minor-unit decimals (2 for INR/USD, 0 for JPY).   |
| `amount_base_minor` | integer         | Amount in INR paise (see FX caveat above).        |
| `fx_rate_micros`    | integer         | Rate currency→INR × 1,000,000 (fixed-point).      |
| `fx_as_of`          | string          | UTC ISO-8601 timestamp of the rate.               |
| `category`          | string \| null  |                                                   |
| `description`       | string \| null  | PII-masked on output.                             |
| `status`            | string          | `pending` \| `approved` \| `rejected`.            |
| `reason`            | string \| null  | Decision note (rejection reason). PII-masked.     |
| `created_at`        | string          | UTC ISO-8601 timestamp.                           |
| `decided_at`        | string \| null  | Set when approved/rejected; null while pending.   |

## Optional: Streamlit UI

`ui/app.py` is a thin Streamlit front-end over the API (submit form, expenses
table, insights button). It reads the API address from `API_BASE`
(default `http://127.0.0.1:8000`):

```bat
python -m pip install streamlit
streamlit run ui/app.py
```
