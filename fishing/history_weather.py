"""Conditions snapshot for a given place and time (past or now).

The SAME function is used when a catch is logged (time = when the photo was taken) and when
recommendations are requested (time = now), so the two feature sets are directly comparable.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fishing import net
from fishing.astro import moon_phase_name, sun_summary

OM_FORECAST = "https://api.open-meteo.com/v1/forecast"
OM_ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
OM_MARINE = "https://marine-api.open-meteo.com/v1/marine"
WX_VARS = ("temperature_2m,wind_speed_10m,wind_direction_10m,wind_gusts_10m,"
           "cloud_cover,precipitation,pressure_msl")


def _get(url: str, params: dict[str, Any]) -> dict[str, Any]:
    """Cached on success, raises (and so is never cached) on failure. See fishing.net."""
    return net.get_json(url, tuple(sorted((k, str(v)) for k, v in params.items())),
                        allow_stale=False)  # never save old data as a catch's conditions


def _idx(hourly: dict[str, Any], when_h: datetime) -> int | None:
    try:
        return hourly["time"].index(f"{when_h:%Y-%m-%dT%H:00}")
    except (KeyError, ValueError):
        return None


def _val(hourly: dict[str, Any], name: str, i: int | None) -> float | None:
    if i is None or i < 0:
        return None
    try:
        v = hourly[name][i]
    except (KeyError, IndexError):
        return None
    return None if v is None else float(v)


def snapshot(
    lat: float,
    lon: float,
    when_utc: datetime,
    *,
    water_temp_f: float | None = None,
    tide: bool = False,
) -> dict[str, Any]:
    """Return {"features": {...}, "sources": {...}, "errors": [...]}.
    Missing values are None (never defaulted); the learning code skips them.

    `tide=True` means saltwater: it turns on the marine model (sea temperature) and NOAA
    tides. Requests go through fishing.net, so a failure is never cached and is retried."""
    now = datetime.now(timezone.utc)
    when_utc = min(when_utc.astimezone(timezone.utc), now)
    when_h = (when_utc + timedelta(minutes=30)).replace(minute=0, second=0, microsecond=0)
    start, end = (when_h - timedelta(days=1)).date(), when_h.date()
    age_days = (now - when_utc).days
    errors: list[str] = []
    f: dict[str, Any] = {}
    src: dict[str, str] = {}

    # ---- weather (Open-Meteo): forecast API covers ~3 months back, archive beyond ----
    try:
        wx = _get(
            OM_FORECAST if age_days <= 80 else OM_ARCHIVE,
            {"latitude": f"{lat:.4f}", "longitude": f"{lon:.4f}", "hourly": WX_VARS,
             "timezone": "UTC",
             "temperature_unit": "fahrenheit", "wind_speed_unit": "mph",
             "precipitation_unit": "inch", "start_date": start.isoformat(),
             "end_date": end.isoformat()},
        )["hourly"]
        i = _idx(wx, when_h)
        f["air_temp_f"] = _val(wx, "temperature_2m", i)
        f["wind_mph"] = _val(wx, "wind_speed_10m", i)
        f["wind_dir_deg"] = _val(wx, "wind_direction_10m", i)
        f["gust_mph"] = _val(wx, "wind_gusts_10m", i)
        f["cloud_pct"] = _val(wx, "cloud_cover", i)
        f["precip_in"] = _val(wx, "precipitation", i)
        p_now, p_prev = _val(wx, "pressure_msl", i), _val(wx, "pressure_msl", None if i is None else i - 3)
        f["pressure_hpa"] = p_now
        f["pressure_d3"] = None if p_now is None or p_prev is None else round(p_now - p_prev, 2)
        if f["air_temp_f"] is None and f["wind_mph"] is None:
            raise LookupError("no data for that hour")
        src["weather"] = "Open-Meteo " + ("model forecast/analysis" if age_days <= 80 else "reanalysis archive")
    except Exception as e:
        errors.append(f"weather: {type(e).__name__}")

    # ---- sea surface temp / waves (model grid cell; saltwater only) ----
    f["sst_f"], f["wave_m"] = None, None
    if tide:
        try:
            mr = _get(
                OM_MARINE,
                {"latitude": f"{lat:.4f}", "longitude": f"{lon:.4f}",
                 "hourly": "sea_surface_temperature,wave_height", "timezone": "UTC",
                 "start_date": start.isoformat(), "end_date": end.isoformat()},
            )["hourly"]
            i = _idx(mr, when_h)
            sst_c = _val(mr, "sea_surface_temperature", i)
            f["sst_f"] = None if sst_c is None else round(sst_c * 9 / 5 + 32, 1)
            f["wave_m"] = _val(mr, "wave_height", i)
        except Exception:
            pass  # open water only; on a coastline cell with no data this is simply blank

    # ---- astronomy ----
    try:
        sun = sun_summary(lat, lon, when_h)
        f["light_window"] = sun["window"]
        f["sun_elev_deg"] = round(float(sun["elevation_deg"]), 1)
        f["moon_phase"] = moon_phase_name(when_h)
    except Exception as e:
        errors.append(f"astro: {type(e).__name__}")

    # ---- tide (NOAA predictions, saltwater only) ----
    f["tide_state"], f["tide_cycle"] = None, None
    measured_wt = None
    if tide:
        try:
            from fishing.noaa import MAX_MEASURED_TEMP_NM, fetch_noaa

            readings, info, noaa_errs = fetch_noaa(lat, lon, when_h)
            # "no station within range" is a normal answer, not a failure worth retrying
            for k in ("noaa-stations", "noaa-tides"):
                if k in noaa_errs and "beyond the" not in noaa_errs[k]:
                    errors.append(f"{k}: {noaa_errs[k]}"[:120])
            if info:
                f["tide_state"], f["tide_cycle"] = info["state"], info["cycle"]
                src["tide"] = f"NOAA predictions, {info['station_name']}"
            # measured water temp is a live reading, so only trust it for "right now"
            if (now - when_utc) < timedelta(hours=2):
                for k in ("coops_wtmp_f", "buoy_wtmp_f"):
                    r = readings.get(k)
                    if r and r.value is not None and (r.distance_nm or 0) <= MAX_MEASURED_TEMP_NM:
                        measured_wt = float(r.value)
                        break
        except Exception as e:
            errors.append(f"tide: {type(e).__name__}")

    # ---- water temp used for learning ----
    if water_temp_f is not None:
        f["water_temp_f"], src["water_temp"] = float(water_temp_f), "entered by you"
    elif measured_wt is not None:
        f["water_temp_f"], src["water_temp"] = measured_wt, "NOAA measured"
    elif f.get("sst_f") is not None:
        f["water_temp_f"], src["water_temp"] = f["sst_f"], "model sea surface temp"
    else:
        f["water_temp_f"] = None

    f["hour_utc"] = when_h.isoformat()
    return {"features": f, "sources": src, "errors": errors}
