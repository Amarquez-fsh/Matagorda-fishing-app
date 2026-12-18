"""Storage for catches (with photos) and marked spots.

Persistence: set DATABASE_URL (env var or Streamlit secret) to a hosted Postgres database
(Neon, Supabase, etc.) and everything survives restarts and redeploys. Without it the app
falls back to a local SQLite file, which a cloud host WIPES on restart. backend() tells the UI
which one is in use so it can warn.

Photos are stored in the database itself (about 200-400 KB each after resizing), so no
separate file storage is needed.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import (Column, Float, Integer, LargeBinary, MetaData, String, Table, Text,
                        create_engine, delete, insert, select, text)

SQLITE_PATH = Path(os.environ.get("FISHING_DB", "data/fishing.db"))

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
    Column("created_at", String(40), nullable=False),
)

_engine = None


def _url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        try:
            import streamlit as st

            url = st.secrets.get("DATABASE_URL")
        except Exception:
            url = None
    if not url:
        SQLITE_PATH.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{SQLITE_PATH}"
    for old in ("postgres://", "postgresql://"):
        if url.startswith(old):
            return "postgresql+psycopg2://" + url[len(old):]
    return url


_fallback_reason: str | None = None


def fallback_reason() -> str | None:
    """Set when the hosted database could not be reached and local storage is in use."""
    return _fallback_reason


def engine():
    """Hosted database if configured and reachable; otherwise a local SQLite file so the app
    still works. The fallback is TEMPORARY on a cloud host, and the UI says so loudly."""
    global _engine, _fallback_reason
    if _engine is not None:
        return _engine
    url = _url()
    try:
        eng = create_engine(url, pool_pre_ping=True, pool_recycle=300)
        _meta.create_all(eng)
        _engine = eng
    except Exception as e:
        if url.startswith("sqlite"):
            raise
        _fallback_reason = ((str(e).splitlines() or [type(e).__name__])[0])[:300]
        SQLITE_PATH.parent.mkdir(parents=True, exist_ok=True)
        eng = create_engine(f"sqlite:///{SQLITE_PATH}")
        _meta.create_all(eng)
        _engine = eng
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
def add_spot(*, name: str, structure: str, lat: float, lon: float,
             faces: str | None, notes: str) -> int:
    with engine().begin() as c:
        res = c.execute(insert(spots).values(
            name=name, structure=structure, lat=lat, lon=lon, faces=faces, notes=notes,
            created_at=_now()))
        return int(res.inserted_primary_key[0])


def list_spots() -> list[dict[str, Any]]:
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
    except Exception as e:
        return [("DATABASE_URL", False, f"could not be read: {type(e).__name__}: {e}")]
    try:
        with engine().connect() as c:
            c.execute(text("SELECT 1"))
    except Exception as e:
        first = (str(e).splitlines() or [type(e).__name__])[0]
        return out + [("Connect", False, first[:300])]
    if _fallback_reason:
        return out + [
            ("Connect to Neon", False, _fallback_reason),
            ("Currently saving to", False,
             "a TEMPORARY local file; everything saved now is erased when the app restarts"),
        ]
    out.append(("Connect and create tables", True, "ok"))
    try:
        sid = add_spot(name="__selftest__", structure="Other", lat=0.0, lon=0.0,
                       faces=None, notes="")
        delete_spot(sid)
        out.append(("Save and delete a test row", True, "ok"))
    except Exception as e:
        first = (str(e).splitlines() or [type(e).__name__])[0]
        out.append(("Save and delete a test row", False, first[:300]))
    return out
