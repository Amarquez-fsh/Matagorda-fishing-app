"""SQLite storage for logged catches. Each catch keeps the conditions snapshot taken at
catch time (JSON), so the learning code never has to re-fetch history."""
from __future__ import annotations

import csv
import io
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

DB_PATH = Path(os.environ.get("FISHING_DB", "data/catches.db"))
PHOTO_DIR = DB_PATH.parent / "photos"

EDITABLE = ("species", "water_type", "bait_type", "bait_name", "color", "length_in", "notes")
EXPORT_COLS = ["caught_at", "lat", "lon", "species", "water_type", "bait_type", "bait_name",
               "color", "length_in", "notes", "conditions", "sources"]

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


@contextmanager
def _conn() -> Iterator[sqlite3.Connection]:
    """Open, commit on success / roll back on error, and always close. (sqlite3's own
    `with conn:` commits but never closes, which leaks a file handle per call.)"""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=10)
    c.row_factory = sqlite3.Row
    try:
        c.executescript(_SCHEMA)
        with c:
            yield c
    finally:
        c.close()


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
        p = Path(row["photo_path"])
        if p.resolve().parent == PHOTO_DIR.resolve():  # only ever delete our own photos
            p.unlink(missing_ok=True)


def update_catch(catch_id: int, **fields: Any) -> None:
    """Edit the parts only the angler knows. Conditions and location stay as captured."""
    bad = set(fields) - set(EDITABLE)
    if bad:
        raise ValueError(f"cannot edit: {sorted(bad)}")
    if not fields:
        return
    sets = ", ".join(f"{k}=?" for k in fields)
    with _conn() as c:
        c.execute(f"UPDATE catches SET {sets} WHERE id=?", (*fields.values(), catch_id))


def export_csv() -> bytes:
    """Backup of every catch (photos are not included). Round-trips through import_csv."""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=EXPORT_COLS)
    w.writeheader()
    with _conn() as c:
        for r in c.execute("SELECT * FROM catches ORDER BY caught_at"):
            w.writerow({k: r[k] for k in EXPORT_COLS})
    return buf.getvalue().encode("utf-8")


def import_csv(data: bytes) -> tuple[int, int]:
    """Merge a backup made by export_csv. Returns (added, skipped_duplicates or invalid).
    A row is a duplicate if time, place and species already exist."""
    rows = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    added = skipped = 0
    with _conn() as c:
        seen = {(r["caught_at"], round(r["lat"], 5), round(r["lon"], 5), r["species"])
                for r in c.execute("SELECT caught_at, lat, lon, species FROM catches")}
        for r in rows:
            try:
                when = datetime.fromisoformat(r["caught_at"])
                if when.tzinfo is None:
                    when = when.replace(tzinfo=timezone.utc)
                when_s = when.astimezone(timezone.utc).isoformat()
                lat, lon = float(r["lat"]), float(r["lon"])
                if not (-90 <= lat <= 90 and -180 <= lon <= 180) or not r["species"].strip():
                    raise ValueError("bad row")
                cond = json.loads(r.get("conditions") or "{}")
                srcs = json.loads(r.get("sources") or "{}")
                length = float(r["length_in"]) if r.get("length_in") else None
            except (KeyError, ValueError, TypeError):
                skipped += 1
                continue
            key = (when_s, round(lat, 5), round(lon, 5), r["species"])
            if key in seen:
                skipped += 1
                continue
            seen.add(key)
            c.execute(
                """INSERT INTO catches (caught_at, lat, lon, species, water_type, bait_type,
                   bait_name, color, length_in, notes, conditions, sources, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (when_s, lat, lon, r["species"], r.get("water_type"), r.get("bait_type"),
                 r.get("bait_name"), r.get("color"), length, r.get("notes"),
                 json.dumps(cond), json.dumps(srcs), datetime.now(timezone.utc).isoformat()),
            )
            added += 1
    return added, skipped
