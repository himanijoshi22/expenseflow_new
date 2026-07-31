"""FastAPI application entrypoint for ExpenseFlow.

Thin wiring layer: loads ``.env``, creates the app, includes the router, and
creates the database tables on startup. All endpoint logic lives in
``app/routes.py``.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from collections.abc import AsyncIterator
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from app.db import init_db
from app.routes import router

# Swagger UI assets are vendored here so /docs works without CDN access.
STATIC_DIR = Path(__file__).parent / "static"

# Load environment variables from a local .env before anything reads them.
load_dotenv()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Create tables on startup. ``init_db`` is idempotent (create-if-absent)."""
    init_db()
    yield


# docs_url=None disables the default CDN-backed Swagger UI; we serve our own
# below from the vendored assets instead.
app = FastAPI(
    title="ExpenseFlow API",
    description="Submit an expense, normalise it to base currency (INR), approve or reject it.",
    version="0.1.0",
    lifespan=lifespan,
    docs_url=None,
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/docs", include_in_schema=False)
def swagger_ui() -> HTMLResponse:
    """Swagger UI served from locally vendored assets (no CDN dependency)."""
    return get_swagger_ui_html(
        openapi_url=app.openapi_url,
        title=f"{app.title} - Swagger UI",
        swagger_js_url="/static/swagger-ui-bundle.js",
        swagger_css_url="/static/swagger-ui.css",
    )


app.include_router(router)
