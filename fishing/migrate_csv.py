"""One-off import of the old CSV catch log (data/catches.csv) into the SQLite catch log.

    python -m fishing.migrate_csv data/catches.csv --tz America/Chicago
    python -m fishing.migrate_csv data/catches.csv --tz America/Chicago --backfill

Old timestamps were naive local times ("2026-12-05 14:30"), so --tz says which zone they
were in. Without --backfill, only the weather you had saved is carried over (air temp, wind,
cloud) and tide / water temp / light / moon stay blank. With --backfill each catch also gets
a fresh conditions snapshot for its place and time (needs network). Values the old log
recorded win over the snapshot. Rerunning is safe: duplicates are skipped.
"""
from __future__ import annotations

import argparse
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from fishing import catchlog
from fishing.catch_ui import water_type_of
from fishing.history_weather import snapshot

LEGACY_TO_FEATURE = {"temp_f": "air_temp_f", "wind_mph": "wind_mph",
                     "wind_dir_deg": "wind_dir_deg", "cloud_pct": "cloud_pct"}


def _clean(v: Any) -> str:
    return "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v).strip()


def migrate(csv_path: str | Path, tz: str = "America/Chicago", backfill: bool = False) -> tuple[int, int]:
    df = pd.read_csv(csv_path, dtype=str)
    zone = ZoneInfo(tz)
    have = {(c["caught_at"], round(c["lat"], 5), round(c["lon"], 5), c["species"])
            for c in catchlog.list_catches()}
    added = skipped = 0
    for r in df.to_dict("records"):
        try:
            when = datetime.strptime(_clean(r.get("timestamp")), "%Y-%m-%d %H:%M")
            when = when.replace(tzinfo=zone).astimezone(timezone.utc)
            lat, lon = float(r["lat"]), float(r["lon"])
        except (ValueError, KeyError, TypeError):
            skipped += 1
            continue
        species = _clean(r.get("species")) or "Other"
        if (when.isoformat(), round(lat, 5), round(lon, 5), species) in have:
            skipped += 1
            continue
        wtype = water_type_of(species) or "Saltwater"
        feats: dict[str, Any] = {}
        sources = {"imported": f"old catches.csv ({tz} times)"}
        if backfill:
            snap = snapshot(lat, lon, when, tide=(wtype == "Saltwater"))
            feats, sources = snap["features"], {**snap["sources"], **sources}
        for old, new in LEGACY_TO_FEATURE.items():
            try:
                feats[new] = float(r[old])
            except (KeyError, TypeError, ValueError):
                pass
        jpeg = None
        photo = _clean(r.get("photo_path"))
        if photo and Path(photo).is_file():
            jpeg = Path(photo).read_bytes()
        catchlog.add_catch(
            caught_at=when, lat=lat, lon=lon, species=species, water_type=wtype,
            bait_type="Other", bait_name=_clean(r.get("bait_type")),
            color=_clean(r.get("bait_color")), length_in=None, notes=_clean(r.get("notes")),
            conditions=feats, sources=sources, jpeg=jpeg)
        added += 1
    return added, skipped


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("csv")
    ap.add_argument("--tz", default="America/Chicago")
    ap.add_argument("--backfill", action="store_true")
    a = ap.parse_args()
    if not Path(a.csv).is_file():
        raise SystemExit(f"{a.csv} not found")
    if catchlog.DB_PATH.exists():
        shutil.copy(catchlog.DB_PATH, f"{catchlog.DB_PATH}.bak")
        print(f"Backed up existing database to {catchlog.DB_PATH}.bak")
    n, s = migrate(a.csv, a.tz, a.backfill)
    print(f"Imported {n} catch(es); skipped {s} duplicate or unreadable row(s).")
