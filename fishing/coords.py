"""Shared coordinate validation."""
from __future__ import annotations

import math
from typing import Any

DEFAULT_COORDS = (28.6689, -95.9431)  # Matagorda Bay


def valid_coords(lat: Any, lon: Any) -> bool:
    """True only for finite coordinates away from the poles and the antimeridian."""
    try:
        la, lo = float(lat), float(lon)
    except (TypeError, ValueError):
        return False
    if not (math.isfinite(la) and math.isfinite(lo)):
        return False
    return abs(la) < 89.9 and abs(lo) < 179.9


def as_point(d: Any) -> tuple[float, float] | None:
    """(lat, lon) from a dict with 'lat'/'lon', or None if missing or invalid."""
    try:
        la, lo = float(d["lat"]), float(d["lon"])
    except (KeyError, TypeError, ValueError):
        return None
    return (la, lo) if valid_coords(la, lo) else None
