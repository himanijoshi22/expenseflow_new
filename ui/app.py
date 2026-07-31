"""Streamlit front-end for the ExpenseFlow API.

A thin PoC UI over the FastAPI backend. It talks to the API purely over HTTP
with ``httpx``; it holds no business logic and no database access of its own.

The API base URL is read from the ``API_BASE`` environment variable and
defaults to ``http://127.0.0.1:8000``. The app offers three things: a form to
submit a new expense, a table of existing expenses, and a button that fetches
AI-generated spending insights. Connection failures are surfaced as a friendly
message rather than a stack trace.

Run with:  streamlit run ui/app.py
"""

from __future__ import annotations

import os

import httpx
import streamlit as st

API_BASE = os.getenv("API_BASE", "http://127.0.0.1:8000").rstrip("/")

# One shared client with a sane timeout so a stalled backend can't hang the UI.
_TIMEOUT = httpx.Timeout(10.0)

_FRIENDLY_CONN_ERROR = (
    f"Could not reach the ExpenseFlow API at **{API_BASE}**. "
    "Is it running? Start it with `python -m uvicorn app.main:app --reload`, "
    "or set the `API_BASE` environment variable to the right address."
)


def _request(method: str, path: str, **kwargs: object) -> httpx.Response | None:
    """Make an HTTP request to the API, rendering friendly errors on failure.

    Returns the ``httpx.Response`` on success, or ``None`` if the call could
    not be completed — in which case an error message has already been shown.
    """
    url = f"{API_BASE}{path}"
    try:
        response = httpx.request(method, url, timeout=_TIMEOUT, **kwargs)
    except httpx.RequestError:
        # Connection refused, DNS failure, timeout, etc. — no HTTP response.
        st.error(_FRIENDLY_CONN_ERROR)
        return None

    if response.is_error:
        detail = _error_detail(response)
        st.error(f"The API returned an error ({response.status_code}): {detail}")
        return None
    return response


def _error_detail(response: httpx.Response) -> str:
    """Pull a human-readable message out of a FastAPI error response body."""
    try:
        body = response.json()
    except ValueError:
        return response.text or "no details"
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, list):
        # Pydantic validation errors come back as a list of {loc, msg, ...}.
        return "; ".join(item.get("msg", str(item)) for item in detail)
    return str(detail) if detail is not None else str(body)


def submit_expense_form() -> None:
    """Render the 'submit an expense' form and POST it to the API."""
    st.subheader("Submit an expense")
    with st.form("submit_expense", clear_on_submit=True):
        amount = st.number_input(
            "Amount", min_value=0.0, step=1.0, format="%.2f",
            help="Amount in the major unit of the chosen currency (e.g. 12.50).",
        )
        currency = st.text_input("Currency", value="INR", max_chars=3).upper()
        category = st.text_input("Category", value="")
        description = st.text_area("Description", value="")
        submitted_by = st.text_input("Submitted by", value="")
        submit = st.form_submit_button("Submit expense")

    if not submit:
        return

    if amount <= 0:
        st.warning("Amount must be greater than zero.")
        return
    if not submitted_by.strip():
        st.warning("'Submitted by' is required.")
        return

    payload = {
        # The API stores money as integer minor units; convert from the major
        # unit the user typed (assumes a 2-dp currency, matching the PoC).
        "amount_minor": int(round(amount * 100)),
        "currency": currency.strip(),
        "category": category.strip() or None,
        "description": description.strip() or None,
        "submitted_by": submitted_by.strip(),
    }
    response = _request("POST", "/expenses", json=payload)
    if response is not None:
        created = response.json()
        st.success(f"Submitted expense #{created['id']} ({created['status']}).")


def expenses_table() -> None:
    """Fetch and display all expenses in a table."""
    st.subheader("Expenses")
    if not st.button("Refresh expenses"):
        st.caption("Click 'Refresh expenses' to load the current list.")
        # Fall through and load once anyway so the section isn't empty on open.

    response = _request("GET", "/expenses")
    if response is None:
        return

    items = response.json().get("items", [])
    if not items:
        st.info("No expenses recorded yet.")
        return

    rows = [
        {
            "ID": item["id"],
            "Amount": f"{item['amount_minor'] / 100:.2f} {item['currency']}",
            "Base (INR)": f"{item['amount_base_minor'] / 100:.2f}",
            "Category": item.get("category") or "—",
            "Description": item.get("description") or "—",
            "Status": item["status"],
        }
        for item in items
    ]
    st.dataframe(rows, hide_index=True, use_container_width=True)


def insights_section() -> None:
    """Render the 'Generate insights' button and show the API's response."""
    st.subheader("Spending insights")
    if not st.button("Generate insights"):
        return

    with st.spinner("Generating insights…"):
        response = _request("GET", "/reports/insights")
    if response is None:
        return

    # The endpoint returns a single free-text string under "insight" — a short
    # summary line and three bullets. Render it as markdown so bullets show.
    insight = response.json().get("insight", "")
    if insight:
        st.markdown(insight)
    else:
        st.info("No insights returned.")


def main() -> None:
    """Compose the three sections of the ExpenseFlow UI."""
    st.set_page_config(page_title="ExpenseFlow", page_icon="💸")
    st.title("💸 ExpenseFlow")
    st.caption(f"Talking to API at {API_BASE}")

    submit_expense_form()
    st.divider()
    expenses_table()
    st.divider()
    insights_section()


if __name__ == "__main__":
    main()
