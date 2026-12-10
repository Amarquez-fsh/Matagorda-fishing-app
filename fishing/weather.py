"""Open-Meteo weather and marine model data, plus hourly trend analysis."""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any


from . import net
from .constants import MARINE_PROVIDER, MARINE_URL, WEATHER_PROVIDER, WEATHER_URL
from .geo import ang_diff
from .models import Reading


def c_to_f(c: float) -> float:
    return c * 9.0 / 5.0 + 32.0


def kmh_to_kts(v: float) -> float:
    return v * 0.539957


WEATHER_VARS = [
    ("air_temp_f", "Air temperature", "°F", "temperature_2m", None),
    ("wind_speed_mph", "Wind speed", "mph", "wind_speed_10m", None),
    ("wind_gusts_mph", "Wind gusts", "mph", "wind_gusts_10m", None),
    ("wind_dir_deg", "Wind direction", "°", "wind_direction_10m", None),
    ("cloud_cover_pct", "Cloud cover", "%", "cloud_cover", None),
    ("precip_in", "Precipitation", "in", "precipitation", None),
    ("pressure_hpa", "Surface pressure", "hPa", "surface_pressure", None),
    ("humidity_pct", "Relative humidity", "%", "relative_humidity_2m", None),
]


MARINE_GROUPS = [
    [("sst_f", "Sea surface temperature", "°F", "sea_surface_temperature", c_to_f)],
    [
        ("wave_height_m", "Wave height", "m", "wave_height", None),
        ("swell_period_s", "Swell period", "s", "swell_wave_period", None),
    ],
    [("ocean_current_kts", "Ocean current speed", "kts", "ocean_current_velocity", kmh_to_kts)],
]


def fetch_conditions(lat: float, lon: float) -> tuple[dict[str, Reading], dict[str, str]]:
    """Returns (readings, errors). Each marine group is requested separately so one
    unsupported variable cannot wipe out the others."""
    readings: dict[str, Reading] = {}
    errors: dict[str, str] = {}

    def run_group(
        group_name: str,
        url: str,
        provider: str,
        spec: list[tuple[str, str, str, str, Any]],
        extra: dict[str, str] | None = None,
    ) -> None:
        try:
            j = net.api_current(url, lat, lon, [s[3] for s in spec], extra)
            cur = j.get("current") or {}
        except Exception as e:  # network error, HTTP error, or API error body
            err = net.short_err(e)
            errors[group_name] = err
            for name, label, unit, _key, _conv in spec:
                readings[name] = Reading(
                    label, None, unit, "unavailable", provider,
                    note=f"Request failed ({err})",
                )
            return
        t = cur.get("time")
        for name, label, unit, key, conv in spec:
            raw = cur.get(key)
            if raw is None:
                readings[name] = Reading(
                    label, None, unit, "unavailable", provider,
                    note="Service returned no value for this location",
                )
                continue
            val = float(raw)
            if conv is not None:
                val = conv(val)
            readings[name] = Reading(
                label, round(val, 2), unit, "modeled", provider,
                timestamp=f"{t} UTC" if t else None,
                grid_lat=j.get("latitude"), grid_lon=j.get("longitude"),
            )

    run_group(
        "weather", WEATHER_URL, WEATHER_PROVIDER, WEATHER_VARS,
        {"temperature_unit": "fahrenheit", "wind_speed_unit": "mph",
         "precipitation_unit": "inch"},
    )
    for i, spec in enumerate(MARINE_GROUPS):
        run_group(f"marine-{spec[0][0]}", MARINE_URL, MARINE_PROVIDER, spec)
    return readings, errors


HOURLY_VARS = [
    "temperature_2m", "surface_pressure", "wind_speed_10m", "wind_direction_10m",
    "wind_gusts_10m", "precipitation", "cloud_cover", "weather_code",
    "uv_index", "shortwave_radiation", "visibility",
]


THUNDER_CODES = {95, 96, 99}


def fetch_hourly(lat: float, lon: float) -> dict[str, Any]:
    params = {
        "latitude": f"{lat:.4f}",
        "longitude": f"{lon:.4f}",
        "hourly": ",".join(HOURLY_VARS),
        "past_days": "3",
        "forecast_days": "2",
        "timezone": "GMT",
        "temperature_unit": "fahrenheit",
        "wind_speed_unit": "mph",
        "precipitation_unit": "inch",
    }
    j = net.get_json(WEATHER_URL, tuple(sorted(params.items())))
    h = j.get("hourly")
    if not h or "time" not in h:
        raise RuntimeError("no hourly data returned")
    return j


def pressure_label(d3: float | None) -> str:
    if d3 is None:
        return "Unavailable"
    if d3 <= -3.0:
        return "Falling fast"
    if d3 <= -1.0:
        return "Falling"
    if d3 < 1.0:
        return "Steady"
    if d3 < 3.0:
        return "Rising"
    return "Rising fast"


def hourly_times_and_index(h: dict[str, Any], now: datetime) -> tuple[list[datetime], int]:
    """Parse the hourly timestamps and find the current hour (last one at or before `now`).
    Shared by the trend analysis and the forecast view so their windows always line up."""
    times = [datetime.strptime(t, "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc) for t in h["time"]]
    past = [i for i, t in enumerate(times) if t <= now]
    if not past:
        raise RuntimeError("hourly data does not cover the current time")
    return times, past[-1]


def compute_trends(j: dict[str, Any], now: datetime) -> dict[str, Any]:
    h = j["hourly"]
    times, idx = hourly_times_and_index(h, now)
    valid_time = times[idx]

    def at(var: str, i: int) -> float | None:
        arr = h.get(var)
        if arr is None or not (0 <= i < len(arr)) or arr[i] is None:
            return None
        return float(arr[i])

    def delta(var: str, i_from: int, i_to: int) -> float | None:
        a, b = at(var, i_from), at(var, i_to)
        return None if a is None or b is None else round(b - a, 2)

    def total(var: str, i0: int, i1: int) -> float | None:
        vals = [at(var, i) for i in range(i0, i1 + 1)]
        vals = [v for v in vals if v is not None]
        return round(sum(vals), 2) if vals else None

    def window(var: str, i0: int, i1: int) -> list[float]:
        return [v for v in (at(var, i) for i in range(i0, i1 + 1)) if v is not None]

    # wind steadiness over the last 6 hours (mean resultant length of direction)
    dirs = window("wind_direction_10m", idx - 5, idx)
    if len(dirs) >= 3:
        x = sum(math.cos(math.radians(d)) for d in dirs) / len(dirs)
        y = sum(math.sin(math.radians(d)) for d in dirs) / len(dirs)
        r = math.hypot(x, y)
        steadiness = "Steady" if r >= 0.9 else "Variable" if r >= 0.7 else "Shifting"
    else:
        r, steadiness = None, "Unavailable"
    d_now, d_6ago = at("wind_direction_10m", idx), at("wind_direction_10m", idx - 6)
    shift_past6 = ang_diff(d_now, d_6ago) if d_now is not None and d_6ago is not None else None
    d_f6 = at("wind_direction_10m", idx + 6)
    shift_next6 = ang_diff(d_f6, d_now) if d_f6 is not None and d_now is not None else None

    def front(i_from: int, i_to: int, shift: float | None) -> str | None:
        dt = delta("temperature_2m", i_from, i_to)
        if shift is None or dt is None or shift < 70.0:
            return None
        if dt <= -5.0:
            return "cold"
        if dt >= 5.0:
            return "warm"
        return None

    thunder_past3 = any(
        (c := at("weather_code", i)) is not None and int(c) in THUNDER_CODES
        for i in range(idx - 2, idx + 1)
    )
    thunder_next12 = any(
        (c := at("weather_code", i)) is not None and int(c) in THUNDER_CODES
        for i in range(idx + 1, idx + 13)
    )

    d3 = delta("surface_pressure", idx - 3, idx)
    outlook = {}
    for k in (3, 6, 12):
        speeds = window("wind_speed_10m", idx + 1, idx + k)
        gusts = window("wind_gusts_10m", idx + 1, idx + k)
        outlook[k] = {
            "max_wind_mph": round(max(speeds), 0) if speeds else None,
            "max_gust_mph": round(max(gusts), 0) if gusts else None,
            "rain_in": total("precipitation", idx + 1, idx + k),
            "pressure_change_hpa": delta("surface_pressure", idx, idx + k),
            "temp_change_f": delta("temperature_2m", idx, idx + k),
        }
    return {
        "valid_time": valid_time,
        "pressure_now": at("surface_pressure", idx),
        "pressure_d3": d3,
        "pressure_d24": delta("surface_pressure", idx - 24, idx),
        "pressure_f6": delta("surface_pressure", idx, idx + 6),
        "pressure_label": pressure_label(d3),
        "temp_d24": delta("temperature_2m", idx - 24, idx),
        "wind_steadiness": steadiness,
        "wind_r": None if r is None else round(r, 2),
        "wind_shift_past6": None if shift_past6 is None else round(shift_past6),
        "wind_shift_next6": None if shift_next6 is None else round(shift_next6),
        "rain_24h": total("precipitation", idx - 23, idx),
        "rain_48h": total("precipitation", idx - 47, idx),
        "rain_72h": total("precipitation", idx - 71, idx),
        "front_past12": front(idx - 12, idx, shift_past6),
        "front_next12": front(idx, idx + 12, ang_diff(at("wind_direction_10m", idx + 12), d_now)
                              if at("wind_direction_10m", idx + 12) is not None and d_now is not None else None),
        "thunder_past3": thunder_past3,
        "thunder_next12": thunder_next12,
        "uv_index": at("uv_index", idx),
        "solar_wm2": at("shortwave_radiation", idx),
        "visibility_mi": None if at("visibility", idx) is None else round(at("visibility", idx) / 1609.34, 1),
        "outlook": outlook,
    }


def forecast_hours(j: dict[str, Any], now: datetime, n: int = 12) -> list[dict[str, Any]]:
    """The next `n` hourly model-forecast rows after the current hour (same hours that
    `compute_trends` summarizes as "next 3/6/12 h"). Fewer rows come back if the series ends
    sooner. A value the service did not provide is None, never a default."""
    h = j["hourly"]
    times, idx = hourly_times_and_index(h, now)

    def at(var: str, i: int) -> float | None:
        arr = h.get(var)
        if arr is None or not (0 <= i < len(arr)) or arr[i] is None:
            return None
        return float(arr[i])

    rows: list[dict[str, Any]] = []
    for i in range(idx + 1, min(idx + n, len(times) - 1) + 1):
        code = at("weather_code", i)
        rows.append(
            {
                "time": times[i],
                "temp_f": at("temperature_2m", i),
                "wind_mph": at("wind_speed_10m", i),
                "gust_mph": at("wind_gusts_10m", i),
                "wind_dir_deg": at("wind_direction_10m", i),
                "cloud_pct": at("cloud_cover", i),
                "precip_in": at("precipitation", i),
                "pressure_hpa": at("surface_pressure", i),
                "thunder": None if code is None else int(code) in THUNDER_CODES,
            }
        )
    return rows


def trend_notes(tr: dict[str, Any]) -> list[str]:
    """Context notes. These are shown to the angler but do NOT change the scores."""
    notes: list[str] = []
    for key, when in (("front_past12", "in the past 12 hours"), ("front_next12", "within the next 12 hours")):
        if tr.get(key):
            notes.append(
                f"Possible {tr[key]} front {when} (a wind shift of 70° or more together with a "
                f"temperature change of 5°F or more). Fish behavior often changes around fronts."
            )
    if tr.get("thunder_past3") or tr.get("thunder_next12"):
        notes.append("Thunderstorms in the model data (past 3 h or next 12 h). Check radar and stay off the water.")
    r24, r72 = tr.get("rain_24h"), tr.get("rain_72h")
    if (r24 is not None and r24 >= 1.0) or (r72 is not None and r72 >= 2.0):
        notes.append(
            f"Heavy recent rain ({r24 if r24 is not None else '?'} in / 24 h, "
            f"{r72 if r72 is not None else '?'} in / 72 h). Expect runoff, lower salinity and "
            "reduced clarity near rivers and back bays; consider setting clarity to Stained."
        )
    if tr.get("pressure_label") in ("Falling fast", "Rising fast"):
        notes.append(
            f"Pressure is {tr['pressure_label'].lower()} ({tr['pressure_d3']:+.1f} hPa over 3 h). "
            "Rapid changes are worth noting, but this app does not assume they help or hurt fishing."
        )
    if tr.get("wind_steadiness") == "Shifting":
        notes.append("Wind direction has been shifting over the last 6 hours, so wind-based positioning is less reliable.")
    return notes
