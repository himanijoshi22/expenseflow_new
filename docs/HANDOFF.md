# ExpenseFlow — Handoff

Audience: whoever runs, deploys, or takes over this service next.
Status: **proof of concept**, not production. See [`../CLAUDE.md`](../CLAUDE.md).

This document describes the code **as it actually is today**, and calls out
where it diverges from the intended design in
[`ARCHITECTURE.md`](ARCHITECTURE.md).

---

## 1. What it does

A small expense submission and approval API. One journey: **submit** an expense
→ **normalise** it to a base currency (INR) → **approve or reject** it. There is
also an optional **insights** endpoint that asks Claude to summarise spending.

- Money is stored as **integer minor units** (INR paise), never a float — see
  [ADR 0001](adr/0001-money-as-integer-minor-units.md).
- Data lives in a single SQLite table, `expenses`.
- No authentication, no authorization, no multi-tenancy. Anyone who can reach
  the port can read and write every expense.

---

## 2. How it works

### Request flow

```
client → app/main.py (FastAPI app) → app/routes.py (endpoints)
             │                              │
             │ get_db dependency            ├─ app/schemas.py  (validate in / serialise out)
             ▼                              ├─ app/models.py   (ORM row)
        app/db.py (SQLAlchemy)              └─ app/insights.py (Anthropic call, insights only)
             │
             ▼
      SQLite: expenseflow.db
```

- **`app/main.py`** — creates the FastAPI app, calls `load_dotenv()`, includes
  the router, and on startup runs `init_db()` (a lifespan hook) to create tables
  if absent. It also serves Swagger UI at `/docs` from **vendored static assets**
  (`app/static/`), so `/docs` works with no CDN/internet access.
- **`app/db.py`** — SQLAlchemy engine against `DATABASE_URL`
  (default `sqlite:///./expenseflow.db`), `SessionLocal`, and the `get_db`
  request-scoped session dependency. `init_db()` calls `create_all` — **no
  migration framework**; the schema is created directly from the ORM model.
- **`app/models.py`** — the `Expense` ORM model / `expenses` table. A DB `CHECK`
  constraint pins `status` to `pending|approved|rejected`; there is an index on
  `status` for the reviewer-queue filter.
- **`app/schemas.py`** — pydantic v2 models. Note two behaviours a deploy
  engineer should know about:
  - **PII masking on output**: `description` and `reason` have emails and phone
    numbers redacted (`[redacted-email]`, `[redacted-phone]`) in every response.
    The stored value is untouched.
  - `ExpenseCreate` **requires `submitted_by`** (validated) but the field is
    **not persisted** — see divergences below.
- **`app/routes.py`** — all endpoints; orchestrates validate → (create) convert
  → persist → serialise.
- **`app/insights.py`** — best-effort call to the Anthropic Messages API. It
  **never raises**: on a missing key, network error, or API failure it logs and
  returns a safe fallback string.

### Data & persistence

- **Single file: `expenseflow.db`** in the process working directory (unless
  `DATABASE_URL` overrides it). This *is* the database — losing it loses all
  data.
- Created automatically on first startup. No migrations, so **schema changes
  require recreating the file** (or manual SQL) in this PoC.
- **Backup = copy the file** while the app is stopped (or use SQLite's online
  backup). There is no external datastore.

---

## 3. What a deployment engineer needs to know

### Runtime

- **Python 3.12**, run under Uvicorn:
  `python -m uvicorn app.main:app --reload` (drop `--reload` in any real deploy).
- Binds to `127.0.0.1:8000` by default. Set host/port via Uvicorn flags
  (`--host 0.0.0.0 --port 8000`).
- **Single process assumed.** SQLite + `check_same_thread=False` is fine for one
  Uvicorn worker. Do **not** scale to multiple workers/replicas against the same
  SQLite file — concurrent writers will contend and can lock.

### Configuration (environment / `.env`)

Loaded from a `.env` in the working directory via python-dotenv. **No secrets in
code.**

| Variable            | Required?        | Purpose                                                            |
| ------------------- | ---------------- | ------------------------------------------------------------------ |
| `ANTHROPIC_API_KEY` | Only for insights | Enables `GET /reports/insights`. Absent → that endpoint returns a fallback string; everything else works. |
| `DATABASE_URL`      | No               | Overrides the SQLite location. Default `sqlite:///./expenseflow.db`. |
| `SSL_CERT_FILE` / `REQUESTS_CA_BUNDLE` | No | CA bundle so the Anthropic SDK trusts a TLS-inspecting proxy's root CA. Falls back to the OS trust store (`/etc/ssl/certs/ca-certificates.crt`) if present. |

Today `.env` contains only `ANTHROPIC_API_KEY`.

### Networking & external dependencies

- **Inbound**: HTTP on the chosen port. No TLS termination in-app — put it behind
  a reverse proxy if exposed.
- **Outbound**: only `app/insights.py` makes an external call — HTTPS to the
  Anthropic API. If egress is blocked or the key is unset, insights degrade
  gracefully; the core journey has **no external dependency**.

### Health & observability

- **Health check**: `GET /health` → `200 {"status":"ok"}`. No DB/FX dependency —
  it confirms only that the process is up. Use it for liveness probes.
- **Logging**: standard library `logging`; insights failures are logged via
  `logger.exception`. No structured logging, metrics, or tracing.

### Security posture (PoC — read before exposing)

- **No auth** on any endpoint. Do not expose to an untrusted network without a
  gateway in front.
- PII masking is **output-only** and best-effort (regex for emails/phones) — it
  is not a compliance control.
- The insights endpoint sends expense data (amounts, categories, statuses;
  **not** free-text descriptions) to Anthropic. Confirm this is acceptable for
  your data-handling policy before enabling it.

---

## 4. Divergences from `ARCHITECTURE.md` (important)

The architecture doc describes the intended design; the code differs in these
material ways:

1. **FX conversion is not implemented.** `POST /expenses` has a `TODO(FX)`: it
   hardcodes `fx_rate_micros = 1_000_000` (rate 1.0), assumes a 2-decimal
   currency, and sets `amount_base_minor = amount_minor`. There is **no
   `app/fx.py`**, no outbound FX call, and therefore **no `502`-on-FX-failure
   behaviour** yet. Base amounts are currently *not* true INR conversions unless
   the input currency is already INR.
2. **`GET /reports/insights` exists** (Anthropic-backed) — an addition not in the
   architecture doc.
3. **`submitted_by` is required by the request schema but not stored.**
4. **No test suite.** There is no `tests/` directory; `python -m pytest -q`
   currently collects zero tests, despite the pytest convention.
5. **No `requirements.txt` and no `.env.example`.** Dependencies are only in the
   venv; install list is documented in [`../README.md`](../README.md).
6. **`scripts/seed_attack.py`** exists (a data-seeding/testing helper) — review
   before running it against any shared database.

---

## 5. Smoke test after deploy

```bash
# 1. process is up
curl -s localhost:8000/health                       # -> {"status":"ok"}

# 2. submit → read → approve
curl -s -X POST localhost:8000/expenses \
  -H 'Content-Type: application/json' \
  -d '{"amount_minor":1250,"currency":"INR","category":"meals","submitted_by":"smoke"}'
curl -s localhost:8000/expenses                      # -> {"items":[...]}
curl -s -X POST localhost:8000/expenses/1/approve    # -> status "approved"

# 3. insights (only meaningful if ANTHROPIC_API_KEY is set)
curl -s localhost:8000/reports/insights              # -> {"insight":"..."}
```

Full endpoint reference: [`../README.md`](../README.md).
