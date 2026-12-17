"""Shared SQLAlchemy setup for the inbox, velocity and case stores.

An in-memory SQLite database (test and demo mode) lives on one shared connection, which is not safe
to use from several threads at once (the API, the traffic generator and parallel page requests).
For that case every session holds a process-wide lock; file and server databases are unaffected.
"""
from contextlib import contextmanager
import threading
from typing import Callable, ContextManager, Tuple

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

_MEMORY_URLS = ("sqlite://", "sqlite:///:memory:")
_memory_lock = threading.RLock()


def is_memory(url: str) -> bool:
    return url in _MEMORY_URLS


def make_engine(url: str) -> Engine:
    # Managed PostgreSQL URLs can use either spelling. Select the installed
    # psycopg2 driver explicitly even if SQLAlchemy changes its default.
    if url.startswith(("postgres://", "postgresql://")):
        url = "postgresql+psycopg2://" + url.split("://", 1)[1]
    kwargs: dict = {}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 15}
        if is_memory(url):
            kwargs["poolclass"] = StaticPool
    return create_engine(url, **kwargs)


def session_factory(engine: Engine, url: str) -> Callable[[], ContextManager[Session]]:
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    if not is_memory(url):
        return maker

    @contextmanager
    def locked():
        with _memory_lock:
            with maker() as s:
                yield s

    return locked


def engine_and_sessions(url: str, metadata) -> Tuple[Engine, Callable[[], ContextManager[Session]]]:
    engine = make_engine(url)
    with _memory_lock:
        metadata.create_all(engine)
    return engine, session_factory(engine, url)
