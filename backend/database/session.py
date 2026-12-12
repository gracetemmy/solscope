from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from backend.config import get_settings
from backend.database.models import ApiCall, Base

_engine = None
_Session: sessionmaker | None = None


def get_engine():
    global _engine, _Session
    if _engine is None:
        url = get_settings().database_url
        _engine = create_engine(url, future=True)
        if url.startswith("sqlite"):
            @event.listens_for(_engine, "connect")
            def _pragmas(conn, _):
                cur = conn.cursor()
                cur.execute("PRAGMA journal_mode=WAL")
                cur.execute("PRAGMA busy_timeout=10000")
                cur.execute("PRAGMA foreign_keys=ON")
                cur.close()
        _Session = sessionmaker(_engine, expire_on_commit=False)
    return _engine


def init_db() -> None:
    Base.metadata.create_all(get_engine())


def session() -> Session:
    get_engine()
    assert _Session is not None
    return _Session()


def utcnow() -> datetime:
    """Naive UTC datetime (the storage convention)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def data_now() -> datetime:
    """The moment "last hour" / "last 24h" windows over STORED data count back from.

    Live database: the current time. Frozen snapshot: the collector's last logged call, because counting back from
    today would present the missing days as market inactivity. The UI labels these pages as a snapshot.
    """
    s_ = get_settings()
    if s_.is_snapshot:
        with session() as s:
            last = s.scalar(text("SELECT MAX(ts) FROM api_calls WHERE provider = :p"), {"p": s_.source_label}) \
                or s.scalar(text("SELECT MAX(observed_at) FROM market_observations"))
        if last:
            return last if isinstance(last, datetime) else datetime.fromisoformat(str(last))
    return utcnow()


def db_call_logger(provider: str, endpoint: str, status: int | None, latency_ms: float, error: str | None) -> None:
    with session() as s:
        s.add(ApiCall(ts=utcnow(), provider=provider, endpoint=endpoint, status=status,
                      latency_ms=round(latency_ms, 1), error=error))
        s.commit()
