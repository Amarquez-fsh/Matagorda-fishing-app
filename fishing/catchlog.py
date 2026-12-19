"""Storage for catches (with photos) and marked spots.

Persistence: set DATABASE_URL (env var or Streamlit secret) to a hosted Postgres database
(Neon, Supabase, etc.) and everything survives restarts and redeploys. Without any URL the app
uses a local SQLite file (fine for local development; a cloud host WIPES it on restart).

If a hosted URL IS configured but cannot be reached (for example 'password authentication
failed'), engine() RAISES DatabaseUnavailable instead of quietly saving to a temporary file,
so spots can no longer vanish into fallback storage. Set the environment variable
ALLOW_SQLITE_FALLBACK=1 to get the old behavior back (the UI then warns loudly, and Neon is
retried every 30 seconds).

Photos are stored in the database itself (about 200-400 KB each after resizing).
"""
from __future__ import annotations

import json
import math
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import (Column, Float, Integer, LargeBinary, MetaData, String, Table, Text,
                        create_engine, delete, insert, select, text)
from sqlalchemy import inspect as sa_inspect

SQLITE_PATH = Path(os.environ.get("FISHING_DB", "data/fishing.db"))
RETRY_S = 30
_URL_KEYS = ("DATABASE_URL", "NEON_DATABASE_URL", "POSTGRES_URL")

_meta = MetaData()
catches = Table(
    "catch_log", _meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("caught_at", String(40), nullable=False),     # ISO 8601, UTC
    Column("lat", Float, nullable=False),
    Column("lon", Float, nullable=False),
    Column("species", String(120), nullable=False),
    Column("water_type", String(20)),
    Column("bait_type", String(80)),
    Column("bait_name", String(200)),
    Column("color", String(120)),
    Column("length_in", Float),
    Column("notes", Text),
    Column("photo", LargeBinary),                         # resized JPEG bytes
    Column("conditions", Text, nullable=False),           # JSON snapshot at catch time
    Column("sources", Text),
    Column("created_at", String(40), nullable=False),
)
spots = Table(
    "marked_spots", _meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("name", String(200)),
    Column("structure", String(120), nullable=False),
    Column("lat", Float, nullable=False),
    Column("lon", Float, nullable=False),
    Column("faces", String(4)),                           # compass side the edge faces, or NULL
    Column("notes", Text),
    Column("source", String(40)),                         # manual / import / catch
    Column("created_at", String(40), nullable=False),
)

_engine = None
_fallback_reason: str | None = None
_fail: tuple[float, str] | None = None
_last_try = 0.0
_url_source = "none"


class DatabaseUnavailable(RuntimeError):
    """A hosted database is configured but cannot be reached."""


# ---------------------------------------------------------------- connection
def _find_url() -> tuple[str | None, str]:
    """(url, where it came from). Env vars win over Streamlit secrets."""
    for k in _URL_KEYS:
        if os.environ.get(k):
            return os.environ[k], f"environment variable {k}"
    try:
        import streamlit as st

        sec = st.secrets
        for k in _URL_KEYS:
            if k in sec and sec[k]:
                return str(sec[k]), f"Streamlit secret {k}"
        for section in ("db", "database", "neon", "postgres"):
            if section in sec:
                for k in ("url", "URL", "DATABASE_URL", "database_url"):
                    if k in sec[section] and sec[section][k]:
                        return str(sec[section][k]), f"Streamlit secret [{section}].{k}"
    except Exception:
        pass
    return None, "none"


def _url() -> str:
    global _url_source
    url, _url_source = _find_url()
    if not url:
        SQLITE_PATH.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{SQLITE_PATH}"
    # Strip a pasted  psql 'postgresql://...'  wrapper, quotes and whitespace.
    m = re.search(r"postgres(?:ql)?(?:\+\w+)?://[^\s'\"]+", url)
    url = (m.group(0) if m else url).strip().strip("'\"")
    for old in ("postgres://", "postgresql://"):
        if url.startswith(old):
            url = "postgresql+psycopg2://" + url[len(old):]
            break
    if "neon.tech" in url and "sslmode=" not in url:
        url += ("&" if "?" in url else "?") + "sslmode=require"
    return url


def _connect(url: str):
    kw: dict[str, Any] = {"pool_pre_ping": True, "pool_recycle": 300}
    if not url.startswith("sqlite"):
        kw["connect_args"] = {"connect_timeout": 10}
    eng = create_engine(url, **kw)
    _meta.create_all(eng)
    cols = {c["name"] for c in sa_inspect(eng).get_columns("marked_spots")}
    if "source" not in cols:  # migrate tables created before this column existed
        with eng.begin() as c:
            c.execute(text("ALTER TABLE marked_spots ADD COLUMN source VARCHAR(40)"))
    return eng


def _first_line(e: Exception) -> str:
    return ((str(e).splitlines() or [type(e).__name__])[0])[:300]


def fallback_reason() -> str | None:
    """Set only when ALLOW_SQLITE_FALLBACK=1 and the hosted database could not be reached."""
    return _fallback_reason


def engine():
    global _engine, _fallback_reason, _fail, _last_try
    now = time.monotonic()
    if _engine is not None:
        if _fallback_reason is None or now - _last_try < RETRY_S:
            return _engine
    elif _fail is not None and now - _fail[0] < RETRY_S:
        raise DatabaseUnavailable(_fail[1])
    _last_try = now
    url = _url()
    try:
        eng = _connect(url)
    except Exception as e:
        if url.startswith("sqlite"):
            raise
        reason = _first_line(e)
        if os.environ.get("ALLOW_SQLITE_FALLBACK") == "1":
            _fallback_reason = reason
            if _engine is None:
                SQLITE_PATH.parent.mkdir(parents=True, exist_ok=True)
                _engine = _connect(f"sqlite:///{SQLITE_PATH}")
            return _engine
        _fail = (now, reason)
        raise DatabaseUnavailable(reason) from e
    _engine, _fallback_reason, _fail = eng, None, None
    return _engine


def backend() -> str:
    return "sqlite" if engine().dialect.name == "sqlite" else "postgres"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------- catches
def add_catch(
    *, caught_at: datetime, lat: float, lon: float, species: str, water_type: str,
    bait_type: str, bait_name: str, color: str, length_in: float | None, notes: str,
    conditions: dict[str, Any], sources: dict[str, Any], jpeg: bytes | None = None,
) -> int:
    with engine().begin() as c:
        res = c.execute(insert(catches).values(
            caught_at=caught_at.astimezone(timezone.utc).isoformat(), lat=lat, lon=lon,
            species=species, water_type=water_type, bait_type=bait_type, bait_name=bait_name,
            color=color, length_in=length_in, notes=notes, photo=jpeg,
            conditions=json.dumps(conditions), sources=json.dumps(sources), created_at=_now(),
        ))
        return int(res.inserted_primary_key[0])


def list_catches(species: str | None = None) -> list[dict[str, Any]]:
    cols = [col for col in catches.c if col.name != "photo"]   # keep blobs out of the list
    q = select(*cols).order_by(catches.c.caught_at.desc())
    if species:
        q = q.where(catches.c.species == species)
    with engine().connect() as c:
        rows = [dict(r._mapping) for r in c.execute(q)]
    for d in rows:
        d["conditions"] = json.loads(d["conditions"] or "{}")
        d["sources"] = json.loads(d["sources"] or "{}")
        d["caught_dt"] = datetime.fromisoformat(d["caught_at"])
    return rows


def get_photo(catch_id: int) -> bytes | None:
    with engine().connect() as c:
        row = c.execute(select(catches.c.photo).where(catches.c.id == catch_id)).first()
    return bytes(row[0]) if row and row[0] else None


def delete_catch(catch_id: int) -> None:
    with engine().begin() as c:
        c.execute(delete(catches).where(catches.c.id == catch_id))


# ---------------------------------------------------------------- marked spots
def _point(lat: Any, lon: Any) -> tuple[float, float]:
    la, lo = float(lat), float(lon)
    if not (math.isfinite(la) and math.isfinite(lo) and -90 <= la <= 90 and -180 <= lo <= 180):
        raise ValueError(f"Invalid coordinates: {lat}, {lon}")
    return la, lo


def add_spot(*, name: str | None, structure: str, lat: float, lon: float,
             faces: str | None = None, notes: str | None = "",
             source: str | None = None) -> int:
    """The ONE writer for marked spots: the Add form, the catch-log map, catch logging and
    the Excel/CSV import all go through here (or add_spots), into `marked_spots`."""
    la, lo = _point(lat, lon)
    with engine().begin() as c:
        res = c.execute(insert(spots).values(
            name=name or "", structure=structure, lat=la, lon=lo, faces=faces,
            notes=notes or "", source=source, created_at=_now()))
        return int(res.inserted_primary_key[0])


def add_spots(rows: list[dict[str, Any]], *, source: str = "import") -> tuple[int, int]:
    """Bulk insert in ONE transaction. Skips spots already saved (same type, ~1 m apart).
    Returns (saved, duplicates). Raises on any database error, so nothing is half-saved."""
    seen = {(round(s["lat"], 5), round(s["lon"], 5), (s["structure"] or "").lower())
            for s in list_spots()}
    saved = dups = 0
    with engine().begin() as c:
        for r in rows:
            la, lo = _point(r["lat"], r["lon"])
            key = (round(la, 5), round(lo, 5), r["structure"].lower())
            if key in seen:
                dups += 1
                continue
            seen.add(key)
            c.execute(insert(spots).values(
                name=r.get("name") or "", structure=r["structure"], lat=la, lon=lo,
                faces=r.get("faces"), notes=r.get("notes") or "", source=source,
                created_at=_now()))
            saved += 1
    return saved, dups


def list_spots() -> list[dict[str, Any]]:
    """Every saved and imported spot. No owner / source / radius filter."""
    with engine().connect() as c:
        return [dict(r._mapping) for r in c.execute(select(spots).order_by(spots.c.id))]


def delete_spot(spot_id: int) -> None:
    with engine().begin() as c:
        c.execute(delete(spots).where(spots.c.id == spot_id))


# ---------------------------------------------------------------- self-test
def diagnose() -> list[tuple[str, bool, str]]:
    """Step-by-step check: (label, ok, detail). Never reveals the password."""
    from sqlalchemy.engine import make_url

    out: list[tuple[str, bool, str]] = []
    try:
        u = make_url(_url())
        pw = f"set ({len(u.password)} characters)" if u.password else "MISSING"
        if u.drivername.startswith("sqlite"):
            out.append(("DATABASE_URL", False,
                        "not found, so the app is using a local file that cloud hosts erase"))
        else:
            out.append(("DATABASE_URL", True, f"host {u.host}, user {u.username}, "
                        f"database {u.database}, password {pw}"))
        out.append(("URL came from", True, _url_source))
    except Exception as e:
        return [("DATABASE_URL", False, f"could not be read: {type(e).__name__}: {e}")]
    try:
        with engine().connect() as c:
            c.execute(text("SELECT 1"))
    except Exception as e:
        return out + [("Connect", False, _first_line(e))]
    if _fallback_reason:
        return out + [
            ("Connect to Neon", False, _fallback_reason),
            ("Currently saving to", False,
             "a TEMPORARY local file; everything saved now is erased when the app restarts"),
        ]
    out.append(("Connect and create tables", True, f"ok ({backend()})"))
    try:
        sid = add_spot(name="__selftest__", structure="Other", lat=0.0, lon=0.0,
                       faces=None, notes="", source="selftest")
        delete_spot(sid)
        out.append(("Save and delete a test row", True, "ok"))
        out.append(("Spots currently stored", True, str(len(list_spots()))))
    except Exception as e:
        out.append(("Save and delete a test row", False, _first_line(e)))
    return out
