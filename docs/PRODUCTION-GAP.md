# ExpenseFlow — Production Gap Analysis

Audit of the current codebase against a production bar. ExpenseFlow is a
proof of concept (see [`../CLAUDE.md`](../CLAUDE.md)); this document is the
distance between where it is and what shipping real expense data would require.

- **Classification**: *Blocking* = must be closed before handling real users or
  real financial data. *Deferrable* = real gap, acceptable to stage after
  launch with a tracked owner.
- **Effort**: rough engineer-days for one engineer, excluding review/infra
  procurement. "h" = hours.

## Summary

| # | Area | Verdict | Effort |
|---|------|---------|--------|
| 1 | Authentication & key rotation | 🔴 Blocking | 4–6 d |
| 2 | Input validation | 🟡 Deferrable (2 items blocking) | 1–2 d |
| 3 | Rate limiting | 🔴 Blocking | 0.5–1 d |
| 4 | Observability & logging | 🔴 Blocking | 2–3 d |
| 5 | Error handling | 🟡 Deferrable | 1–2 d |
| 6 | DB migrations & pooling | 🔴 Blocking | 3–5 d |
| 7 | Secrets management | 🔴 Blocking (quick win inside) | 5 min + 1–2 d |
| 8 | Tests & coverage | 🔴 Blocking | 3–5 d |
| 9 | Deployment & health checks | 🔴 Blocking | 2–3 d |
| 10 | Data privacy | 🔴 Blocking | 3–5 d + legal |

**Immediate quick win:** there is no `.gitignore`. Add one for `.env`,
`*.db`, `.venv/` **now** — it is 5 minutes and prevents committing secrets and
financial data. (Both are currently untracked but nothing enforces that.)

---

## 1. Authentication & key rotation — 🔴 Blocking

**Gap.** There is no authentication or authorization anywhere. `grep` over
`app/*.py` finds no middleware, API-key check, `Authorization` handling, or auth
dependency. Every endpoint is fully public: anyone who can reach the port can
submit, list, read, approve, and reject every expense. There is no user identity
model — `submitted_by` is an unauthenticated free-text string that is not even
persisted, and approve/reject record no actor. The only credential in the system
is `ANTHROPIC_API_KEY`; it is read fresh from the environment per call
(`os.getenv`), so rotation is possible by restart, but there is no rotation
policy, no dual-key overlap window, and no scoping.

**Why blocking.** An approval workflow with no authenticated approver has no
integrity — approvals are not attributable and cannot be trusted. This is the
single largest gap.

**Effort.** ~4–6 d: authentication (gateway/OIDC or a FastAPI auth dependency +
user store), an authenticated actor recorded on submit/approve/reject, and a
documented key-rotation runbook for the Anthropic key.

## 2. Input validation — 🟡 Deferrable (2 items blocking)

**Gap.** pydantic v2 gives a decent baseline: types are enforced, `amount_minor`
must be `> 0`, `currency` must be a 3-letter alphabetic code (upper-cased), and
`reason`/`submitted_by` must be non-blank. Missing:

- **(blocking) Unbounded free-text.** `description` and `category` have no length
  limit — a client can store arbitrarily large strings (storage/DoS, oversized
  LLM prompts). Add max-length caps.
- **(blocking) Currency exponent not validated.** The code accepts any 3-letter
  code and assumes a 2-decimal exponent (`ARCHITECTURE.md` §4B says to reject
  unknown currencies with `422`; the code does not). Submitting JPY/KWD would
  compute a wrong base amount once FX is wired.
- No upper bound on `amount_minor` (absurd/overflow values accepted).
- `category` is free text, not an enum.

**Why mostly deferrable.** Types and the core money invariant are enforced; the
two items above are cheap and should be pulled forward.

**Effort.** ~1–2 d.

## 3. Rate limiting — 🔴 Blocking

**Gap.** None. No throttling on any endpoint (no `slowapi`/limiter, no gateway
config). `GET /reports/insights` triggers a **paid Anthropic API call** on every
request with no limit — a trivial cost-amplification / financial-DoS vector — and
write endpoints can be flooded against the single SQLite writer.

**Why blocking.** An unauthenticated, un-throttled endpoint that spends money per
request cannot be public.

**Effort.** ~0.5–1 d (per-IP/per-principal limits via `slowapi` or, preferably,
at the gateway; stricter budget on the insights route).

## 4. Observability & logging — 🔴 Blocking

**Gap.** Minimal. Only `app/insights.py` obtains a logger; there is no logging
configuration anywhere (`basicConfig`/`dictConfig` absent), so nothing is set up
— app logs rely on Python's last-resort handler (WARNING+ to stderr). No
structured logs, no request/access logging beyond Uvicorn's default, no
correlation/request IDs, no metrics (latency, error rate, insight cost), no
tracing, and no error aggregation (e.g. Sentry).

**Why blocking.** With no request logs and no error tracking, a production
incident is undebuggable and silent failures are invisible.

**Effort.** ~2–3 d: structured JSON logging + a request-logging middleware with
correlation IDs, basic metrics, and error-tracking wiring.

## 5. Error handling — 🟡 Deferrable

**Gap.** The happy and known-error paths are handled: FastAPI returns
`{"detail": ...}`; routes raise `404`/`409`/`422` deliberately; insights is
best-effort and never raises. Weaker spots: no global exception handler, so an
unexpected error (e.g. a failed `db.commit()`) surfaces as a default `500` with
no structured body or logged context; DB/commit failures are not caught or
retried; there is no standard error envelope/error-code taxonomy; and the FX
failure path specified in `ARCHITECTURE.md` (`502`, no row) does not exist yet
because FX itself is stubbed.

**Why deferrable.** Behaviour is correct for known cases; hardening the unknown
cases is important but not launch-gating on its own.

**Effort.** ~1–2 d.

## 6. Database migrations & pooling — 🔴 Blocking

**Gap.** Schema is created via `Base.metadata.create_all` in `init_db()` — there
is **no migration framework** (no Alembic), so any schema change requires
recreating the DB or hand-written SQL, with no version history or rollback. The
datastore is a single **SQLite file** with `check_same_thread=False`; it is a
single-writer engine safe only for one process. There is no real connection
pooling and no path to horizontal scaling — multiple Uvicorn workers/replicas
against the same file will contend and lock.

**Why blocking.** No migration path means no safe evolution of a system of
record; SQLite means no durability/HA story for financial data.

**Effort.** ~3–5 d: move to PostgreSQL, introduce Alembic (baseline + first
migration), and configure pooling (SQLAlchemy pool / PgBouncer).

## 7. Secrets management — 🔴 Blocking (contains a 5-minute quick win)

**Gap.** Secrets live in a plaintext `.env` loaded by python-dotenv. There is
**no `.gitignore`**, so `.env` (and `expenseflow.db`) are one `git add` away from
being committed — they are currently untracked, but nothing enforces it. No
secret manager (Vault/AWS Secrets Manager/etc.), no encryption of the secret at
rest, no audit of secret access.

**Why blocking.** The Anthropic key being one careless commit from public is an
unacceptable production risk.

**Effort.** `.gitignore` for `.env`/`*.db`/`.venv` — **~5 minutes, do now**.
Secret-manager integration + removing plaintext secrets from disk — ~1–2 d.

## 8. Tests & coverage — 🔴 Blocking

**Gap.** There are no tests. No `tests/` directory, no `conftest.py`, no
`test_*.py`; `python -m pytest -q` collects zero. No coverage measurement and no
CI. `scripts/seed_attack.py` is a manual security probe, not an automated test.
(Note: it assumes descriptions are fed to the LLM, but the insights endpoint only
sends `amount`/`category`/`status` — so that specific injection path is not
currently wired.)

**Why blocking.** A financial workflow with zero automated tests cannot be
changed safely; every deploy is a guess.

**Effort.** ~3–5 d: the journey end-to-end, the three `ARCHITECTURE.md` §4 edge
cases, schema/validation tests, coverage gate, and a CI pipeline.

## 9. Deployment & health checks — 🔴 Blocking

**Gap.** The documented run command is `uvicorn app.main:app --reload` — a
development server. There is no Dockerfile, no pinned dependencies
(`requirements.txt`/lockfile absent → non-reproducible builds), no process/worker
configuration, and no deployment manifest. `GET /health` is **liveness only** —
it deliberately touches neither the DB nor any dependency, so there is no
**readiness** probe confirming the app can actually serve (DB reachable, etc.).
Graceful startup exists via the lifespan hook; graceful shutdown/draining is not
addressed.

**Why blocking.** No reproducible artifact and no readiness signal means no safe,
observable rollout.

**Effort.** ~2–3 d: pinned deps + Dockerfile, a readiness endpoint that checks
the DB, worker/config for the target platform, and a deploy manifest.

## 10. Data privacy for expense data — 🔴 Blocking

**Gap.** Expense records are financial PII, and protections are thin:

- **Encryption at rest**: none. The SQLite file is plaintext on disk; anyone with
  file access reads every amount and description.
- **PII masking is output-only and best-effort**: `schemas.py` regex-redacts
  emails/phones from `description`/`reason` **in responses only** — the raw value
  is stored unmasked, and the regexes miss anything that isn't an email/phone.
- **Access control**: none (ties to gap #1) — no authorization, no audit trail of
  who viewed or decided an expense.
- **Third-party egress**: `GET /reports/insights` sends `amount`/`category`/
  `status` (not descriptions) to Anthropic. Limited, but still data leaving your
  boundary — needs a DPA/policy sign-off and an opt-out.
- **Retention/deletion**: no retention policy and no delete endpoint (no
  right-to-erasure path).
- **Transport**: no TLS in-app; must sit behind a terminating proxy.

**Why blocking.** Storing real expense data without encryption at rest, access
control, or a retention policy is a compliance and breach risk.

**Effort.** ~3–5 d engineering (encryption at rest, retention + deletion,
access-audit logging), **plus** legal/DPA review for the Anthropic egress — the
legal track can dominate the timeline.

---

## Suggested sequencing

1. **Now (minutes):** add `.gitignore` (#7 quick win).
2. **Foundation (blocks everything):** auth + actor identity (#1), Postgres +
   Alembic (#6), pinned deps + Dockerfile + readiness (#9).
3. **Safety net:** test suite + CI (#8), observability (#4), rate limiting (#3).
4. **Data & hardening:** privacy controls (#10), remaining validation (#2),
   error-handling hardening (#5).
