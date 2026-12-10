"""Sun position, light windows and moon phase. Computed locally, no network."""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any





def solar_decl_eqtime(when: datetime) -> tuple[float, float]:
    """Solar declination (radians) and equation of time (minutes)."""
    doy = when.timetuple().tm_yday
    g = 2.0 * math.pi / 365.0 * (doy - 1 + (when.hour - 12) / 24.0)
    eqtime = 229.18 * (
        0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
        - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g)
    )
    decl = (
        0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g)
        - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g)
        - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g)
    )
    return decl, eqtime


def solar_elevation_deg(lat: float, lon: float, when: datetime) -> float:
    decl, eqtime = solar_decl_eqtime(when)
    minutes = when.hour * 60.0 + when.minute + when.second / 60.0
    tst = minutes + eqtime + 4.0 * lon  # true solar time, minutes (lon east-positive)
    ha = math.radians(tst / 4.0 - 180.0)
    lat_r = math.radians(lat)
    cosz = math.sin(lat_r) * math.sin(decl) + math.cos(lat_r) * math.cos(decl) * math.cos(ha)
    return 90.0 - math.degrees(math.acos(max(-1.0, min(1.0, cosz))))


def sun_events(lat: float, lon: float, day: datetime) -> dict[str, datetime | None]:
    """Solar noon, sunrise/sunset (90.833 deg) and civil dawn/dusk (96 deg) for a UTC date."""
    base = day.replace(hour=0, minute=0, second=0, microsecond=0)
    decl, eqtime = solar_decl_eqtime(base.replace(hour=12))
    lat_r = math.radians(lat)
    out: dict[str, datetime | None] = {
        "solar_noon": base + timedelta(minutes=720.0 - 4.0 * lon - eqtime)
    }
    denom = math.cos(lat_r) * math.cos(decl)
    for name, zen, rising in (
        ("sunrise", 90.833, True),
        ("sunset", 90.833, False),
        ("civil_dawn", 96.0, True),
        ("civil_dusk", 96.0, False),
    ):
        if abs(denom) < 1e-9:
            out[name] = None
            continue
        cosha = math.cos(math.radians(zen)) / denom - math.tan(lat_r) * math.tan(decl)
        if abs(cosha) > 1.0:  # sun never crosses this angle that day (polar day/night)
            out[name] = None
            continue
        ha = math.degrees(math.acos(cosha))
        offset = 4.0 * (lon + ha) if rising else 4.0 * (lon - ha)
        out[name] = base + timedelta(minutes=720.0 - offset - eqtime)
    return out


def sun_summary(lat: float, lon: float, now: datetime) -> dict[str, Any]:
    days = [sun_events(lat, lon, now + timedelta(days=d)) for d in (-1, 0, 1)]

    def pick(key: str, future: bool) -> datetime | None:
        times = [e[key] for e in days if e[key] is not None]
        if future:
            c = [t for t in times if t > now]
            return min(c) if c else None
        c = [t for t in times if t <= now]
        return max(c) if c else None

    noons = [e["solar_noon"] for e in days if e["solar_noon"] is not None]
    noon = min(noons, key=lambda t: abs((t - now).total_seconds()))
    elev = solar_elevation_deg(lat, lon, now)
    before_noon = now < noon
    if elev < -6.0:
        window = "Night"
    elif elev < 3.0:
        window = "Dawn / Civil Twilight" if before_noon else "Dusk / Civil Twilight"
    elif abs((now - noon).total_seconds()) / 3600.0 <= 2.0:
        window = "Midday"
    else:
        window = "Morning" if before_noon else "Afternoon"
    return {
        "elevation_deg": round(elev, 1),
        "window": window,
        "solar_noon": noon,
        "next_sunrise": pick("sunrise", True),
        "next_sunset": pick("sunset", True),
        "next_civil_dawn": pick("civil_dawn", True),
        "next_civil_dusk": pick("civil_dusk", True),
        "last_sunrise": pick("sunrise", False),
        "last_sunset": pick("sunset", False),
    }


def moon_phase_name(when: datetime) -> str:
    """Astronomical moon phase from the mean synodic month (computed, not looked up)."""
    known_new = datetime(2000, 1, 6, 18, 14, tzinfo=timezone.utc)
    age = ((when - known_new).total_seconds() / 86400.0) % 29.530588853
    return phase_from_age(age)


def phase_from_age(age: float) -> str:
    if age < 1.85 or age >= 27.68:
        return "New Moon"
    if age < 5.54:
        return "Waxing Crescent"
    if age < 9.23:
        return "First Quarter"
    if age < 12.92:
        return "Waxing Gibbous"
    if age < 16.61:
        return "Full Moon"
    if age < 20.30:
        return "Waning Gibbous"
    if age < 23.99:
        return "Last Quarter"
    return "Waning Crescent"


def suggest_tide_cycle(moon_phase: str) -> str:
    if moon_phase in ("New Moon", "Full Moon"):
        return "Spring Tide"
    if moon_phase in ("First Quarter", "Last Quarter"):
        return "Neap Tide"
    return "Transitional"


def suggest_light_window(lon: float) -> str:
    """Rough local solar time from longitude. A suggestion only; the user can change it."""
    now_utc = datetime.now(timezone.utc)
    solar_hour = (now_utc.hour + now_utc.minute / 60.0 + lon / 15.0) % 24.0
    if 5.0 <= solar_hour < 7.0:
        return "Dawn / Civil Twilight"
    if 7.0 <= solar_hour < 11.0:
        return "Morning"
    if 11.0 <= solar_hour < 15.0:
        return "Midday"
    if 15.0 <= solar_hour < 18.0:
        return "Afternoon"
    if 18.0 <= solar_hour < 20.0:
        return "Dusk / Civil Twilight"
    return "Night"
