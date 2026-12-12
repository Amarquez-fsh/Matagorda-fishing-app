"""SQLite storage for logged catches. Each catch keeps the conditions snapshot taken at
catch time (JSON), so the learning code never has to re-fetch history."""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DB_PATH = Path(os.environ.get("FISHING_DB", "data/catches.db"))
PHOTO_DIR = DB_PATH.parent / "photos"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS catches (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    caught_at   TEXT NOT NULL,          -- ISO 8601, UTC
    lat         REAL NOT NULL,
    lon         REAL NOT NULL,
    species     TEXT NOT NULL,
    water_type  TEXT,                   -- Saltwater / Freshwater
    bait_type   TEXT,
    bait_name   TEXT,
    color       TEXT,
    length_in   REAL,
    notes       TEXT,
    photo_path  TEXT,
    conditions  TEXT NOT NULL,          -- JSON feature dict (see history_weather.snapshot)
    sources     TEXT,                   -- JSON: where location/time/species/weather came from
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_catches_species ON catches(species);
"""


def _conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    c.executescript(_SCHEMA)
    return c


def add_catch(
    *,
    caught_at: datetime,
    lat: float,
    lon: float,
    species: str,
    water_type: str,
    bait_type: str,
    bait_name: str,
    color: str,
    length_in: float | None,
    notes: str,
    conditions: dict[str, Any],
    sources: dict[str, Any],
    jpeg: bytes | None = None,
) -> int:
    with _conn() as c:
        cur = c.execute(
            """INSERT INTO catches (caught_at, lat, lon, species, water_type, bait_type,
               bait_name, color, length_in, notes, conditions, sources, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                caught_at.astimezone(timezone.utc).isoformat(),
                lat, lon, species, water_type, bait_type, bait_name, color, length_in, notes,
                json.dumps(conditions), json.dumps(sources),
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        cid = int(cur.lastrowid)
        if jpeg:
            PHOTO_DIR.mkdir(parents=True, exist_ok=True)
            path = PHOTO_DIR / f"{cid}.jpg"
            path.write_bytes(jpeg)
            c.execute("UPDATE catches SET photo_path=? WHERE id=?", (str(path), cid))
    return cid


def list_catches(species: str | None = None) -> list[dict[str, Any]]:
    q, args = "SELECT * FROM catches", ()
    if species:
        q, args = q + " WHERE species=?", (species,)
    with _conn() as c:
        rows = c.execute(q + " ORDER BY caught_at DESC", args).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["conditions"] = json.loads(d["conditions"] or "{}")
        d["sources"] = json.loads(d["sources"] or "{}")
        d["caught_dt"] = datetime.fromisoformat(d["caught_at"])
        out.append(d)
    return out


def delete_catch(catch_id: int) -> None:
    with _conn() as c:
        row = c.execute("SELECT photo_path FROM catches WHERE id=?", (catch_id,)).fetchone()
        c.execute("DELETE FROM catches WHERE id=?", (catch_id,))
    if row and row["photo_path"]:
        Path(row["photo_path"]).unlink(missing_ok=True)
