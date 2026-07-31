"""Database wiring for ExpenseFlow.

Provides the SQLAlchemy engine (SQLite, file ``expenseflow.db``), a
``SessionLocal`` factory, the declarative ``Base``, a ``get_db`` FastAPI
dependency, and ``init_db`` to create all tables. PoC per CLAUDE.md — SQLite
only, no migrations.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

# The DB path is not a secret, but allow an override (e.g. in tests) via env.
# Default matches CLAUDE.md: a SQLite file named expenseflow.db in the CWD.
DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite:///./expenseflow.db")

# check_same_thread=False is required for SQLite under FastAPI, where the
# session may be used across threads within the request lifecycle.
engine: Engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False},
    future=True,
)

SessionLocal: sessionmaker[Session] = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    future=True,
)


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


def get_db() -> Iterator[Session]:
    """Yield a database session for the duration of a request.

    FastAPI dependency: the session is always closed once the request
    finishes, whether or not it raised.
    """
    db: Session = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """Create all tables registered on ``Base.metadata``.

    Imports the models module for its side effect of registering the ORM
    models on ``Base`` before creating tables. Safe to call repeatedly —
    ``create_all`` is a no-op for tables that already exist.
    """
    # Imported here (not at module top) to avoid a circular import:
    # models.py imports Base from this module.
    from app import models  # noqa: F401  (registers models on Base.metadata)

    Base.metadata.create_all(bind=engine)
