"""NOAA CO-OPS tide predictions / station water temperature and NDBC buoy observations."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any


from . import net
from .geo import calc_nm
from .models import Reading
from .weather import c_to_f


COOPS_META_URL = "https://api.tidesandcurrents.noaa.gov/mdapi/prod/webapi/stations.json"


COOPS_DATA_URL = "https://api.tidesandcurrents.noaa.gov/api/prod/datagetter"


NDBC_LATEST_URL = "https://www.ndbc.noaa.gov/data/latest_obs/latest_obs.txt"


NOAA_APP_NAME = "fishing_intelligence_prototype"


COOPS_PROVIDER = "NOAA CO-OPS"


NDBC_PROVIDER = "NOAA NDBC buoy"


MAX_TIDE_STATION_NM = 60.0   # nearest tide-prediction station must be within this


MAX_MEASURED_TEMP_NM = 40.0  # measured water temperature must be this close


MAX_BUOY_WAVE_NM = 60.0


MAX_OBS_AGE_H = 3.0          # older observations are treated as unavailable


SLACK_WINDOW_MIN = 30        # within this many minutes of a high/low counts as slack


def nearest_tide_station(lat: float, lon: float) -> tuple[float, dict[str, Any]]:
    j = net.get_json_daily(COOPS_META_URL, (("type", "tidepredictions"),))
    stations = j.get("stations") or j.get("stationList") or []
    best: tuple[float, dict[str, Any]] | None = None
    for s in stations:
        try:
            s_lat = float(s["lat"])
            s_lon = float(s.get("lng", s.get("lon")))
        except (KeyError, TypeError, ValueError):
            continue
        d = calc_nm(lat, lon, s_lat, s_lon)
        if best is None or d < best[0]:
            best = (d, s)
    if best is None:
        raise RuntimeError("station list was empty")
    return best


TideEvent = tuple[datetime, float, str]  # (time UTC, height ft, "H" | "L")


def fetch_tide_events(station_id: str, now: datetime) -> list[TideEvent]:
    """NOAA high/low predictions from yesterday to ~2 weeks ahead, sorted by time.

    Goes through the cached net.get_json, so calling this again for the same station and
    day (e.g. for the forecast view) costs no extra request."""
    params = {
        "product": "predictions",
        "application": NOAA_APP_NAME,
        "begin_date": (now - timedelta(days=1)).strftime("%Y%m%d"),
        "end_date": (now + timedelta(days=15)).strftime("%Y%m%d"),
        "datum": "MLLW",
        "station": station_id,
        "time_zone": "gmt",
        "units": "english",
        "interval": "hilo",
        "format": "json",
    }
    j = net.get_json(COOPS_DATA_URL, tuple(sorted(params.items())))
    events: list[TideEvent] = []
    for p in j.get("predictions") or []:
        t = datetime.strptime(p["t"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
        events.append((t, float(p["v"]), str(p["type"]).upper()))
    events.sort(key=lambda e: e[0])
    return events


def tide_state_at(events: list[TideEvent], when: datetime) -> dict[str, Any]:
    """Tide stage at any moment, derived from predicted high/low times (not observations).
    Raises RuntimeError if the predictions do not bracket `when`."""
    prev = [e for e in events if e[0] <= when]
    nxt = [e for e in events if e[0] > when]
    if not prev or not nxt:
        raise RuntimeError("predictions do not bracket the current time")
    prev_e, next_e = prev[-1], nxt[0]
    mins_to_next = (next_e[0] - when).total_seconds() / 60.0
    mins_since_prev = (when - prev_e[0]).total_seconds() / 60.0
    if min(mins_to_next, mins_since_prev) <= SLACK_WINDOW_MIN:
        state = "Slack"
    else:
        state = "Incoming" if next_e[2] == "H" else "Outgoing"

    range_now = abs(next_e[1] - prev_e[1])
    pair_ranges = [abs(events[i + 1][1] - events[i][1]) for i in range(len(events) - 1)]
    mean_range = sum(pair_ranges) / len(pair_ranges) if pair_ranges else 0.0
    ratio = range_now / mean_range if mean_range > 0 else 1.0
    cycle = "Spring Tide" if ratio >= 1.15 else "Neap Tide" if ratio <= 0.85 else "Transitional"
    return {
        "state": state,
        "cycle": cycle,
        "next_type": "High" if next_e[2] == "H" else "Low",
        "next_time": next_e[0],
        "mins_to_next": mins_to_next,
        "range_ft": round(range_now, 2),
        "mean_range_ft": round(mean_range, 2),
        "ratio": round(ratio, 2),
    }


def tide_status(station_id: str, now: datetime) -> dict[str, Any]:
    """Current tide stage derived from NOAA high/low predictions (not observations)."""
    return tide_state_at(fetch_tide_events(station_id, now), now)


def coops_water_temp(station_id: str, now: datetime) -> tuple[float, str, float, float]:
    """Latest measured water temperature (°F) at a CO-OPS station. Raises if none."""
    params = {
        "product": "water_temperature",
        "application": NOAA_APP_NAME,
        "date": "latest",
        "station": station_id,
        "time_zone": "gmt",
        "units": "english",
        "format": "json",
    }
    j = net.get_json(COOPS_DATA_URL, tuple(sorted(params.items())))
    data = j.get("data") or []
    if not data or data[-1].get("v") in (None, ""):
        raise RuntimeError("station has no water temperature sensor or no recent value")
    row = data[-1]
    t = datetime.strptime(row["t"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
    if (now - t).total_seconds() > MAX_OBS_AGE_H * 3600:
        raise RuntimeError("latest water temperature is older than the freshness limit")
    meta = j.get("metadata") or {}
    return float(row["v"]), f"{t:%Y-%m-%d %H:%M} UTC", float(meta.get("lat", "nan")), float(
        meta.get("lon", "nan")
    )


def parse_latest_obs(text: str) -> list[dict[str, str]]:
    cols: list[str] | None = None
    rows: list[dict[str, str]] = []
    for line in text.splitlines():
        if line.startswith("#"):
            parts = line.lstrip("#").split()
            if parts and parts[0] == "STN" and cols is None:
                cols = parts
            continue
        if not cols:
            continue
        parts = line.split()
        if len(parts) >= len(cols):
            rows.append(dict(zip(cols, parts)))
    return rows


def parse_num(row: dict[str, str], key: str) -> float | None:
    v = row.get(key)
    if v is None or v == "MM":
        return None
    try:
        return float(v)
    except ValueError:
        return None


def buoy_readings(lat: float, lon: float, now: datetime) -> dict[str, Reading]:
    """Nearest fresh NDBC buoy observations of water temperature and waves."""
    rows = parse_latest_obs(net.get_text(NDBC_LATEST_URL))
    if not rows:
        raise RuntimeError("could not parse the NDBC latest-observations file")
    candidates = []
    for r in rows:
        try:
            r_lat, r_lon = float(r["LAT"]), float(r["LON"])
            t = datetime(
                int(r["YYYY"]), int(r["MM"]), int(r["DD"]), int(r["hh"]), int(r["mm"]),
                tzinfo=timezone.utc,
            )
        except (KeyError, ValueError):
            continue
        if (now - t).total_seconds() > MAX_OBS_AGE_H * 3600:
            continue
        candidates.append((calc_nm(lat, lon, r_lat, r_lon), r, r_lat, r_lon, t))
    candidates.sort(key=lambda c: c[0])

    out: dict[str, Reading] = {}

    def pick(key: str, max_nm: float) -> tuple[float, dict[str, str], float, float, datetime] | None:
        for c in candidates:
            if c[0] > max_nm:
                return None
            if parse_num(c[1], key) is not None:
                return c
        return None

    specs = [
        ("buoy_wtmp_f", "Water temperature (buoy)", "°F", "WTMP", c_to_f, MAX_MEASURED_TEMP_NM),
        ("buoy_wvht_m", "Wave height (buoy)", "m", "WVHT", None, MAX_BUOY_WAVE_NM),
        ("buoy_dpd_s", "Dominant wave period (buoy)", "s", "DPD", None, MAX_BUOY_WAVE_NM),
    ]
    for name, label, unit, key, conv, max_nm in specs:
        c = pick(key, max_nm)
        if c is None:
            out[name] = Reading(
                label, None, unit, "unavailable", NDBC_PROVIDER,
                note=f"No buoy with a fresh value within {max_nm:.0f} NM",
            )
            continue
        dist, row, r_lat, r_lon, t = c
        v = float(parse_num(row, key))  # type: ignore[arg-type]
        if conv is not None:
            v = conv(v)
        out[name] = Reading(
            label, round(v, 2), unit, "measured", NDBC_PROVIDER,
            timestamp=f"{t:%Y-%m-%d %H:%M} UTC", grid_lat=r_lat, grid_lon=r_lon,
            note=f"Buoy {row.get('STN')}, {dist:.1f} NM away", distance_nm=dist,
        )
    return out


def fetch_noaa(
    lat: float, lon: float, now: datetime
) -> tuple[dict[str, Reading], dict[str, Any] | None, dict[str, str]]:
    """Returns (readings, tide_info or None, errors)."""
    readings: dict[str, Reading] = {}
    errors: dict[str, str] = {}
    tide_info: dict[str, Any] | None = None

    try:
        dist, station = nearest_tide_station(lat, lon)
        sid, sname = str(station["id"]), str(station.get("name", "?"))
        if dist > MAX_TIDE_STATION_NM:
            errors["noaa-tides"] = (
                f"nearest tide-prediction station ({sname}) is {dist:.0f} NM away, "
                f"beyond the {MAX_TIDE_STATION_NM:.0f} NM limit"
            )
        else:
            try:
                tide_info = tide_status(sid, now)
                tide_info.update(station_id=sid, station_name=sname, distance_nm=dist)
            except Exception as e:
                errors["noaa-tides"] = net.short_err(e)
            try:
                v, ts, g_lat, g_lon = coops_water_temp(sid, now)
                readings["coops_wtmp_f"] = Reading(
                    "Water temperature (tide station)", round(v, 1), "°F", "measured",
                    COOPS_PROVIDER, timestamp=ts, grid_lat=g_lat, grid_lon=g_lon,
                    note=f"{sname} ({sid}), {dist:.1f} NM away", distance_nm=dist,
                )
            except Exception as e:
                readings["coops_wtmp_f"] = Reading(
                    "Water temperature (tide station)", None, "°F", "unavailable",
                    COOPS_PROVIDER, note=f"{sname}: {net.short_err(e)}",
                )
    except Exception as e:
        errors["noaa-stations"] = net.short_err(e)

    try:
        readings.update(buoy_readings(lat, lon, now))
    except Exception as e:
        errors["noaa-buoys"] = net.short_err(e)
        for name, label, unit in [
            ("buoy_wtmp_f", "Water temperature (buoy)", "°F"),
            ("buoy_wvht_m", "Wave height (buoy)", "m"),
            ("buoy_dpd_s", "Dominant wave period (buoy)", "s"),
        ]:
            readings[name] = Reading(label, None, unit, "unavailable", NDBC_PROVIDER,
                                     note=f"Request failed ({net.short_err(e)})")
    return readings, tide_info, errors
