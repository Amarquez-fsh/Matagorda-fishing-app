"""Astronomical, solar, lunar, and tidal cycle helpers."""

from __future__ import annotations

from datetime import date, datetime, time, timezone
import math
from typing import Any


def moon_phase_name(target_date: date | datetime | None = None) -> str:
    """Return a readable moon phase label for the given date."""
    dt = target_date or datetime.now(timezone.utc)
    if isinstance(dt, datetime):
        d = dt.date()
    else:
        d = dt

    # Reference known new moon: Jan 6, 2000 18:14 UTC
    ref = date(2000, 1, 6)
    days_since = (d - ref).days
    synodic_month = 29.53058867
    phase_age = days_since % synodic_month

    if phase_age < 1.85 or phase_age >= synodic_month - 1.85:
        return "New Moon"
    if phase_age < 7.38:
        return "Waxing Crescent"
    if phase_age < 11.07:
        return "First Quarter"
    if phase_age < 14.77:
        return "Waxing Gibbous"
    if phase_age < 16.61:
        return "Full Moon"
    if phase_age < 22.15:
        return "Waning Gibbous"
    if phase_age < 25.84:
        return "Third Quarter"
    return "Waning Crescent"


def suggest_light_window(
    current_time: datetime | time | None = None,
    cloud_cover_pct: float | None = None,
) -> str:
    """Suggest the active light/time window based on time of day and cloud cover."""
    if isinstance(current_time, datetime):
        t = current_time.time()
    elif isinstance(current_time, time):
        t = current_time
    else:
        t = datetime.now().time()

    hour = t.hour + t.minute / 60.0
    if 5.5 <= hour < 7.5:
        base = "Dawn / Civil Twilight"
    elif 17.0 <= hour < 19.5:
        base = "Dusk / Civil Twilight"
    elif 7.5 <= hour < 17.0:
        base = "Midday / High Sun"
    else:
        base = "Night"

    if base == "Midday / High Sun" and cloud_cover_pct is not None and cloud_cover_pct >= 75.0:
        return "Overcast / Diffused Sun"
    return base


def suggest_tide_cycle(moon_phase: str | None = None) -> str:
    """Suggest tidal amplitude cycle (Spring vs. Neap vs. Normal) from moon phase."""
    phase = (moon_phase or "").lower()
    if "new moon" in phase or "full moon" in phase:
        return "Spring Tide"
    if "quarter" in phase:
        return "Neap Tide"
    return "Normal Tide"


def sun_summary(lat: float, lon: float, target_date: date | None = None) -> dict[str, Any]:
    """Return a clean solar summary dictionary using an approximate solar equation for lat/lon."""
    d = target_date or datetime.now().date()
    day_of_year = d.timetuple().tm_yday

    # Approximate equation of time and solar declination
    gamma = 2.0 * math.pi * (day_of_year - 1) / 365.0
    declination = (
        0.006918
        - 0.399912 * math.cos(gamma)
        + 0.070257 * math.sin(gamma)
        - 0.006758 * math.cos(2 * gamma)
        + 0.000907 * math.sin(2 * gamma)
    )
    lat_rad = math.radians(lat)
    cos_ha = max(-1.0, min(1.0, -math.tan(lat_rad) * math.tan(declination)))
    daylight_hours = round((2.0 * math.degrees(math.acos(cos_ha))) / 15.0, 2)

    return {
        "date": d.isoformat(),
        "latitude": round(lat, 4),
        "longitude": round(lon, 4),
        "daylight_hours": daylight_hours,
        "twilight_note": "Civil twilight peaks near sunrise/sunset (~30 min window).",
    }
