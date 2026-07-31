"""Spending insights via the Anthropic Messages API.

Best-effort helper that summarises a batch of expenses and asks Claude for a
few short observations about the spending. This is an optional, non-critical
feature: any API or network failure is logged and a safe fallback string is
returned so callers never have to handle an exception. PoC per CLAUDE.md.

The ``ANTHROPIC_API_KEY`` is read from the environment (loaded from ``.env`` by
``python-dotenv``); it is never hardcoded.
"""

from __future__ import annotations

import logging
import os

from dotenv import load_dotenv

# Ensure .env is loaded even if this module is imported before app.main.
# load_dotenv is idempotent and does not override already-set env vars.
load_dotenv()

logger = logging.getLogger(__name__)

# Sonnet 4.6: strong summarisation quality at low cost. Kept small on purpose —
# this is a short, bulleted summary, not a long-form generation.
_MODEL = "claude-sonnet-4-6"
_MAX_TOKENS = 256

_FALLBACK = "Insights are unavailable right now. Please try again later."

# The anthropic SDK's httpx client verifies TLS against certifi's CA bundle,
# which omits corporate/proxy root CAs. Behind a TLS-inspecting proxy that
# raises "self-signed certificate in certificate chain". Prefer an explicit
# override, then the OS trust store (which the proxy CA is installed into).
_SYSTEM_CA_BUNDLE = "/etc/ssl/certs/ca-certificates.crt"


def _ca_bundle() -> str | None:
    """Return a CA bundle path that trusts the proxy CA, or ``None`` for the
    SDK default. Checks common override env vars, then the OS trust store."""
    for path in (
        os.getenv("SSL_CERT_FILE"),
        os.getenv("REQUESTS_CA_BUNDLE"),
        _SYSTEM_CA_BUNDLE,
    ):
        if path and os.path.isfile(path):
            return path
    return None


def _summarise(expenses: list[dict]) -> str:
    """Build a compact, one-line-per-expense text summary for the prompt.

    Only the fields relevant to spending patterns are included:
    ``amount_base_minor`` (integer minor units of the INR base currency),
    ``category``, and ``status``. Missing fields degrade gracefully.
    """
    lines: list[str] = []
    for expense in expenses:
        amount = expense.get("amount_base_minor", 0)
        category = expense.get("category", "uncategorised")
        status = expense.get("status", "unknown")
        lines.append(f"- {amount} paise | {category} | {status}")
    return "\n".join(lines)


def generate_insight(expenses: list[dict]) -> str:
    """Return three short bullet insights about the given expenses.

    Summarises ``expenses`` and asks Claude for three brief observations about
    the spending. On any Anthropic API or network error the failure is logged
    and a safe fallback string is returned, so this function never raises.

    :param expenses: Dicts carrying at least ``amount_base_minor``,
        ``category``, and ``status``. Amounts are integer minor units (paise).
    :returns: The model's bullet insights, or a safe fallback on failure.
    """
    if not expenses:
        return "No expenses to analyse yet."

    # .strip() guards against trailing whitespace / CRLF newlines that a .env
    # with Windows line endings leaves on the value — an "\r" in the value makes
    # it an illegal HTTP header and every request fails before it is sent.
    api_key = (os.getenv("ANTHROPIC_API_KEY") or "").strip()
    if not api_key:
        logger.warning("ANTHROPIC_API_KEY is not set; skipping insight generation.")
        return _FALLBACK

    summary = _summarise(expenses)
    prompt = (
        "Here is a list of expenses, one per line, formatted as "
        "`amount (in paise) | category | status`. The base currency is INR.\n\n"
        f"{summary}\n\n"
        "Give exactly three short bullet-point insights about this spending. "
        "Keep each bullet to one concise sentence."
    )

    try:
        # Imported here so a missing/broken SDK can't stop the app from starting;
        # this feature is optional and failures are handled below.
        import anthropic
        from anthropic import DefaultHttpxClient

        # Point the HTTP client at a CA bundle that trusts the proxy CA when one
        # is available; DefaultHttpxClient preserves the SDK's timeouts/limits.
        ca_bundle = _ca_bundle()
        http_client = DefaultHttpxClient(verify=ca_bundle) if ca_bundle else None
        client = anthropic.Anthropic(api_key=api_key, http_client=http_client)
        response = client.messages.create(
            model=_MODEL,
            max_tokens=_MAX_TOKENS,
            messages=[{"role": "user", "content": prompt}],
        )
        return "".join(
            block.text for block in response.content if block.type == "text"
        ).strip() or _FALLBACK
    except Exception:  # noqa: BLE001 — best-effort: log and fall back on any error.
        logger.exception("Failed to generate spending insight.")
        return _FALLBACK
