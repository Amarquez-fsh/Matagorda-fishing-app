"""Streamlit UI for the fishing intelligence prototype. Run: streamlit run app.py"""
from __future__ import annotations

from datetime import date, datetime, timezone
import math
import os
from typing import Any

from PIL import ExifTags, Image
import numpy as np
import pandas as pd
import requests
import streamlit as st
from streamlit_folium import st_folium
from streamlit_js_eval import get_geolocation

from fishing import net
from fishing.astro import moon_phase_name, suggest_light_window, suggest_tide_cycle, sun_summary
from fishing.catch_ui import render_catch_page
from fishing.constants import DEFAULT_LAT, DEFAULT_LON, LIGHT_WINDOWS, MOON_PHASES, TIDE_CYCLES, WEATHER_PROVIDER
from fishing.forecast import WINDOWS, best_times, hourly_feeding, window_summary
from fishing.formatting import fmt_duration, fmt_hour, fmt_local, fmt_or_unavail, viewer_tz
from fishing.geo import cardinal, norm_deg, offset_nm
from fishing.mapview import build_map
from fishing.models import Reading
from fishing.noaa import MAX_MEASURED_TEMP_NM, fetch_noaa, fetch_tide_events
from fishing.scoring import TEMP_SOURCE_LABEL, generate_all_candidate_spots, summarize_species
from fishing.species import SPECIES_DB
from fishing.weather import compute_trends, fetch_conditions, fetch_hourly, forecast_hours, trend_notes
from fishing.zones import SALTWATER_ZONES, check_zone

st.set_page_config(
    page_title="Saltwater & Freshwater Fishing Intelligence",
    layout="wide",
    initial_sidebar_state="expanded",
)

DATA_DIR = "data"
CATCH_CSV = os.path.join(DATA_DIR, "catches.csv")
CATCH_COLS = [
    "timestamp",
    "lat",
    "lon",
    "species",
    "bait_type",
    "bait_color",
    "temp_f",
    "wind_mph",
    "wind_dir_deg",
    "pressure_hpa",
    "cloud_pct",
    "notes",
]


def _ensure_catch_store() -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    if not os.path.exists(CATCH_CSV):
        pd.DataFrame(columns=CATCH_COLS).to_csv(CATCH_CSV, index=False)


def _load_catch_log() -> pd.DataFrame:
    _ensure_catch_store()
    df = pd.read_csv(CATCH_CSV)
    for col in CATCH_COLS:
        if col not in df.columns:
            df[col] = np.nan
    return df[CATCH_COLS]


def _append_catch_row(row: dict[str, Any]) -> None:
    df = _load_catch_log()
    updated = pd.concat([df, pd.DataFrame([row])], ignore_index=True)
    updated.to_csv(CATCH_CSV, index=False)


def _exif_to_deg(vals: Any) -> float:
    d = float(vals[0])
    m = float(vals[1])
    s = float(vals[2])
    return d + (m / 60.0) + (s / 3600.0)


def _extract_photo_meta(uploaded: Any) -> tuple[float | None, float | None, datetime | None]:
    lat: float | None = None
    lon: float | None = None
    dt: datetime | None = None
    try:
        uploaded.seek(0)
        img = Image.open(uploaded)
        raw_exif = img._getexif()
        if not raw_exif:
            return None, None, None
        tags = {ExifTags.TAGS.get(k, k): v for k, v in raw_exif.items()}
        dt_str = tags.get("DateTimeOriginal") or tags.get("DateTime")
        if dt_str:
            try:
                dt = datetime.strptime(str(dt_str), "%Y:%m:%d %H:%M:%S")
            except ValueError:
                dt = None
        gps_raw = tags.get("GPSInfo")
        if isinstance(gps_raw, dict):
            gps = {ExifTags.GPSTAGS.get(k, k): v for k, v in gps_raw.items()}
            if all(k in gps for k in ("GPSLatitude", "GPSLatitudeRef", "GPSLongitude", "GPSLongitudeRef")):
                lat = _exif_to_deg(gps["GPSLatitude"])
                if str(gps["GPSLatitudeRef"]).upper() != "N":
                    lat = -lat
                lon = _exif_to_deg(gps["GPSLongitude"])
                if str(gps["GPSLongitudeRef"]).upper() != "E":
                    lon = -lon
    except Exception:
        return None, None, None
    return lat, lon, dt


def _fetch_photo_weather(lat: float, lon: float, dt: datetime | None) -> dict[str, float]:
    fallback = {
        "temp_f": 70.0,
        "wind_mph": 10.0,
        "wind_dir_deg": 135.0,
        "pressure_hpa": 1015.0,
        "cloud_pct": 25.0,
    }
    try:
        if dt is None:
            url = (
                "https://api.open-meteo.com/v1/forecast"
                f"?latitude={lat}&longitude={lon}"
                "&current=temperature_2m,wind_speed_10m,wind_direction_10m,surface_pressure,cloud_cover"
                "&temperature_unit=fahrenheit&wind_speed_unit=mph&timezone=auto"
            )
            data = requests.get(url, timeout=8).json().get("current") or {}
            return {
                "temp_f": float(data.get("temperature_2m", fallback["temp_f"])),
                "wind_mph": float(data.get("wind_speed_10m", fallback["wind_mph"])),
                "wind_dir_deg": float(data.get("wind_direction_10m", fallback["wind_dir_deg"])),
                "pressure_hpa": float(data.get("surface_pressure", fallback["pressure_hpa"])),
                "cloud_pct": float(data.get("cloud_cover", fallback["cloud_pct"])),
            }

        day_str = dt.strftime("%Y-%m-%d")
        hr_idx = max(0, min(23, dt.hour))
        days_ago = (date.today() - dt.date()).days
        base = "https://archive-api.open-meteo.com/v1/archive" if days_ago > 5 else "https://api.open-meteo.com/v1/forecast"
        url = (
            f"{base}?latitude={lat}&longitude={lon}&start_date={day_str}&end_date={day_str}"
            "&hourly=temperature_2m,wind_speed_10m,wind_direction_10m,surface_pressure,cloud_cover"
            "&temperature_unit=fahrenheit&wind_speed_unit=mph&timezone=auto"
        )
        hourly = requests.get(url, timeout=8).json().get("hourly") or {}
        return {
            "temp_f": float(hourly["temperature_2m"][hr_idx]),
            "wind_mph": float(hourly["wind_speed_10m"][hr_idx]),
            "wind_dir_deg": float(hourly["wind_direction_10m"][hr_idx]),
            "pressure_hpa": float(hourly["surface_pressure"][hr_idx]),
            "cloud_pct": float(hourly["cloud_cover"][hr_idx]),
        }
    except Exception:
        return fallback


def _haversine_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r_nm = 3440.065
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r_nm * math.asin(min(1.0, math.sqrt(a)))


def _bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return norm_deg(math.degrees(math.atan2(y, x)))


def _score_catches_for_conditions(
    df: pd.DataFrame,
    *,
    center_lat: float,
    center_lon: float,
    radius_nm: float,
    species_name: str,
    target_temp_f: float | None,
    target_wind_mph: float | None,
    target_wind_dir: float | None,
    target_pressure_hpa: float | None,
    target_cloud_pct: float | None,
) -> list[dict[str, Any]]:
    if df.empty:
        return []

    work = df.copy()
    work["lat"] = pd.to_numeric(work["lat"], errors="coerce")
    work["lon"] = pd.to_numeric(work["lon"], errors="coerce")
    work = work.dropna(subset=["lat", "lon"])
    if work.empty:
        return []

    work["dist_nm"] = [
        _haversine_nm(center_lat, center_lon, float(r.lat), float(r.lon))
        for r in work.itertuples()
    ]
    in_area = work[work["dist_nm"] <= max(radius_nm * 1.5, 10.0)].copy()
    if in_area.empty:
        in_area = work.copy()

    same_species = in_area[in_area["species"].astype(str).str.lower() == species_name.lower()]
    pool = same_species if not same_species.empty else in_area

    scores: list[float] = []
    for row in pool.itertuples():
        penalties: list[tuple[float, float]] = []

        if target_temp_f is not None and pd.notna(row.temp_f):
            penalties.append((0.32, min(1.5, abs(float(row.temp_f) - target_temp_f) / 20.0)))
        if target_wind_mph is not None and pd.notna(row.wind_mph):
            penalties.append((0.30, min(1.5, abs(float(row.wind_mph) - target_wind_mph) / 12.0)))
        if target_wind_dir is not None and pd.notna(row.wind_dir_deg):
            ang_diff = math.cos(math.radians(float(row.wind_dir_deg) - target_wind_dir))
            penalties.append((0.18, (1.0 - ang_diff) / 2.0))
        if target_pressure_hpa is not None and pd.notna(row.pressure_hpa):
            penalties.append((0.12, min(1.5, abs(float(row.pressure_hpa) - target_pressure_hpa) / 12.0)))
        if target_cloud_pct is not None and pd.notna(row.cloud_pct):
            penalties.append((0.08, min(1.5, abs(float(row.cloud_pct) - target_cloud_pct) / 100.0)))

        if penalties:
            w_sum = sum(w for w, _ in penalties)
            dist = sum(w * d for w, d in penalties) / w_sum
            sim = 100.0 * math.exp(-1.4 * dist)
        else:
            sim = 75.0

        species_bonus = 6.0 if str(row.species).lower() == species_name.lower() else 0.0
        scores.append(round(min(99.5, max(5.0, sim + species_bonus)), 1))

    pool = pool.copy()
    pool["match_score"] = scores
    pool["spot_lat"] = pool["lat"].round(3)
    pool["spot_lon"] = pool["lon"].round(3)

    spots: list[dict[str, Any]] = []
    for (slat, slon), grp in pool.groupby(["spot_lat", "spot_lon"]):
        avg_m = float(grp["match_score"].mean())
        max_m = float(grp["match_score"].max())
        cnt = int(len(grp))
        final_score = round(min(99.9, 0.6 * max_m + 0.4 * avg_m + min(cnt * 2.0, 12.0)), 1)

        best_row = grp.sort_values("match_score", ascending=False).iloc[0]
        lure_counts = grp.groupby(["bait_color", "bait_type"]).size()
        top_color, top_bait = lure_counts.idxmax()
        top_sp = str(grp["species"].mode().iloc[0])

        mean_lat = float(grp["lat"].mean())
        mean_lon = float(grp["lon"].mean())
        d_nm = _haversine_nm(center_lat, center_lon, mean_lat, mean_lon)
        brg = _bearing_deg(center_lat, center_lon, mean_lat, mean_lon)

        w_desc = []
        if pd.notna(best_row["temp_f"]):
            w_desc.append(f"{float(best_row['temp_f']):.0f}°F")
        if pd.notna(best_row["wind_mph"]):
            w_dir_txt = cardinal(float(best_row["wind_dir_deg"])) if pd.notna(best_row["wind_dir_deg"]) else ""
            w_desc.append(f"{float(best_row['wind_mph']):.0f} mph {w_dir_txt}".strip())

        spots.append(
            {
                "lat": round(mean_lat, 4),
                "lon": round(mean_lon, 4),
                "score": final_score,
                "catches": cnt,
                "species": top_sp,
                "lure": f"{top_color} {top_bait}".strip(),
                "structure": f"Logged catch spot ({top_sp} · {top_color} {top_bait})",
                "depth_ft": "Logged",
                "dist_nm": round(d_nm, 1),
                "cardinal": cardinal(brg),
                "cond_summary": ", ".join(w_desc) if w_desc else "Logged catch conditions",
                "notes": str(best_row["notes"] or ""),
            }
        )

    spots.sort(key=lambda s: s["score"], reverse=True)
    return spots


def _learned_heat_points(learned_spots: list[dict[str, Any]]) -> list[list[float]]:
    pts: list[list[float]] = []
    for sp in learned_spots:
        w = max(0.2, min(1.0, sp["score"] / 100.0))
        pts.append([sp["lat"], sp["lon"], round(w, 3)])
        for idx, (d_lat, d_lon) in enumerate(((0.002, 0.0015), (-0.002, 0.001), (0.0015, -0.002))):
            n_lat, n_lon = offset_nm(sp["lat"], sp["lon"], 0.08 + idx * 0.03, idx * 120.0)
            pts.append([n_lat, n_lon, round(max(0.15, w * 0.7), 3)])
    return pts


def data_quality_rows(
    readings: dict[str, Reading], extras: list[Reading]
) -> list[dict[str, Any]]:
    rows = []
    for r in list(readings.values()) + extras:
        rows.append(
            {
                "Variable": r.label,
                "Value": "Unavailable" if r.value is None and r.kind == "unavailable"
                else ("" if r.value is None else f"{r.value:g}"),
                "Unit / text": r.unit,
                "Type": r.kind,
                "Provider": r.provider,
                "Time (UTC)": r.timestamp or "",
                "Source lat": r.grid_lat,
                "Source lon": r.grid_lon,
                "Distance (NM)": r.distance_nm,
                "Note": r.note,
            }
        )
    return rows


def _num(v: float | None, fmt: str = ".0f") -> str:
    return "n/a" if v is None else format(v, fmt)


def forecast_section(
    *,
    profile: Any,
    hourly: dict[str, Any] | None,
    lat: float,
    lon: float,
    moon_phase: str,
    fresh: bool,
    tide_info: dict[str, Any] | None,
    tide_manual: bool,
    light_manual: bool,
    now_utc: datetime,
    tz: Any,
    tz_name: str,
) -> None:
    st.subheader(f"Forecast: best fishing times for {profile.common_name}")
    if hourly is None:
        st.info("Hourly forecast data unavailable right now; the forecast view was skipped.")
        return
    try:
        hours = forecast_hours(hourly, now_utc, max(WINDOWS))
    except Exception as e:
        st.info(f"Forecast unavailable: {net.short_err(e)}")
        return
    if not hours:
        st.info("The hourly forecast has no hours after the current one.")
        return

    tide_events = None
    if not fresh:
        reason = "no NOAA tide predictions are available for this location"
        if tide_info:
            try:
                tide_events = fetch_tide_events(tide_info["station_id"], now_utc)
            except Exception as e:
                reason = f"NOAA tide predictions could not be loaded ({net.short_err(e)})"
        if tide_events is None:
            st.info(
                f"Tide is left out of the forecast scores because {reason}. A manual tide "
                "choice describes right now only, so it is not projected onto later hours."
            )
    used = []
    if tide_events and tide_manual:
        used.append("NOAA tide predictions")
    if light_manual:
        used.append("the computed sun position")
    if used:
        st.caption(
            "Your manual tide/light selections describe right now only, so the forecast "
            f"hours use {' and '.join(used)} instead."
        )

    rows = hourly_feeding(
        profile, hours, lat=lat, lon=lon, moon_phase=moon_phase, tide_events=tide_events
    )

    tabs = st.tabs([f"Next {k} h" for k in WINDOWS])
    for tab, k in zip(tabs, WINDOWS):
        with tab:
            win = rows[:k]
            summ = window_summary(win)
            best = best_times(win)
            if summ["hours"] < k:
                st.info(f"Only {summ['hours']} forecast hours are available for this window.")

            f1, f2, f3, f4 = st.columns(4)
            f1.metric(f"Avg feeding (next {k} h)", f"{summ['avg_feeding']}% ({summ['avg_label']})")
            f2.metric(f"Peak feeding (next {k} h)", f"{summ['peak_feeding']}%")
            f3.metric(
                f"Max wind / gust (next {k} h)",
                f"{_num(summ['max_wind_mph'])} / {_num(summ['max_gust_mph'])} mph",
            )
            f4.metric(f"Rain (next {k} h)", fmt_or_unavail(summ["rain_in"], "in", ".2f"))

            if best["excluded_thunder"]:
                st.warning(
                    f"Thunderstorms are in the model forecast for {best['excluded_thunder']} "
                    f"of these {summ['hours']} hours. Those hours are never recommended. "
                    "Check radar and stay off the water."
                )
            st.markdown("**Best times**")
            if best["flat"]:
                st.markdown("- No hour stands out: every hour in this window scores about the same.")
            elif not best["ranges"]:
                st.markdown("- No hour in this window can be recommended.")
            for r in best["ranges"]:
                when = fmt_hour(r["start"], tz, now_utc)
                if r["hours"] > 1:
                    when += f" to {fmt_hour(r['end'], tz, now_utc)}"
                why = ", ".join(r["drivers"]) or "no single factor stands out"
                st.markdown(f"- **{when}**: feeding {r['peak']}% ({r['label']}); {why}")

            table = []
            for r in win:
                row: dict[str, Any] = {
                    "Time": fmt_hour(r["time"], tz, now_utc),
                    "Feeding (%)": r["feeding"],
                    "Rating": r["label"],
                }
                if not fresh:
                    row["Tide"] = r["tide_state"] or "n/a"
                row.update(
                    {
                        "Light": r["light_window"],
                        "Wind (mph)": "n/a" if r["wind_mph"] is None
                        else f"{r['wind_mph']:.0f}"
                        + (f" {cardinal(r['wind_dir_deg'])}" if r["wind_dir_deg"] is not None else ""),
                        "Gusts (mph)": None if r["gust_mph"] is None else round(r["gust_mph"]),
                        "Cloud (%)": None if r["cloud_pct"] is None else round(r["cloud_pct"]),
                        "Rain (in)": r["precip_in"],
                        "Pressure (hPa)": None if r["pressure_hpa"] is None
                        else round(r["pressure_hpa"], 1),
                        "Thunder": "n/a" if r["thunder"] is None else ("Yes" if r["thunder"] else ""),
                    }
                )
                table.append(row)
            st.dataframe(table, width="stretch", hide_index=True)

    tide_src = (
        f" Tides: NOAA predictions for {tide_info['station_name']} (#{tide_info['station_id']})."
        if tide_events and tide_info else ""
    )
    st.caption(
        "Each hour is scored by the same feeding heuristic as the 'Feeding' figure above, using "
        "the Open-Meteo hourly model forecast (wind, cloud, rain)." + tide_src +
        " Light comes from the computed sun position. Values are for the top of each hour, in "
        f"your browser time zone ({tz_name}). This rates conditions, not catch odds, and "
        "pressure, front and rain context stays out of the score, as above."
    )


def main() -> None:
    page = st.sidebar.radio("Page", ["Conditions & forecast", "Catch log & learned spots"], key="page")
    if page.startswith("Catch"):
        render_catch_page()
        return

    st.title("Saltwater & Freshwater Fishing Intelligence")
    st.caption(
        "Logged catch spot matcher + live weather/NOAA conditions. Weather and ocean model "
        "values come from Open-Meteo; tides and station water temperatures come from NOAA."
    )

    if "lat" not in st.session_state:
        st.session_state["lat"] = DEFAULT_LAT
    if "lon" not in st.session_state:
        st.session_state["lon"] = DEFAULT_LON

    sb = st.sidebar
    sb.header("Setup")

    mode = sb.radio("Mode", ["Saltwater Mode", "Freshwater Mode"], key="mode")
    fresh = mode == "Freshwater Mode"
    species_names = [
        n for n, p in SPECIES_DB.items() if (p.category == "Freshwater") == fresh
    ]
    species_name = sb.selectbox("Target species", species_names, key="species")
    profile = SPECIES_DB[species_name]

    saltwater_zone = "Bay / Inshore"
    force_salt = False
    if not fresh:
        saltwater_zone = sb.selectbox("Water type", SALTWATER_ZONES, key="zone")
        force_salt = sb.checkbox("Treat as saltwater anyway", key="force_salt")

    sb.subheader("Location")
    place_query = sb.text_input(
        "City, port, or area",
        placeholder="e.g. Matagorda, Port Aransas, Galveston",
        key="place_query",
    )
    if sb.button("Set location", key="set_location") and place_query.strip():
        try:
            resp = requests.get(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={
                    "name": place_query.strip(),
                    "count": 5,
                    "language": "en",
                    "format": "json",
                },
                timeout=10,
            )
            resp.raise_for_status()
            results = (resp.json() or {}).get("results") or []
            if results:
                best = results[0]
                st.session_state["lat"] = float(best["latitude"])
                st.session_state["lon"] = float(best["longitude"])
                sb.success(
                    f"Set to {best.get('name')}"
                    + (f", {best.get('admin1')}" if best.get("admin1") else "")
                    + f" ({best['latitude']:.4f}, {best['longitude']:.4f})"
                )
            else:
                sb.warning("No matching city, port, or area found.")
        except Exception as e:
            sb.warning(f"Location lookup failed: {net.short_err(e)}")
    if sb.checkbox("Use my GPS location", key="use_gps"):
        loc = get_geolocation()
        coords = (loc or {}).get("coords") if isinstance(loc, dict) else None
        if coords and "latitude" in coords and "longitude" in coords:
            st.session_state["lat"] = float(coords["latitude"])
            st.session_state["lon"] = float(coords["longitude"])
        else:
            sb.info("Waiting for browser location permission...")
    lat = sb.number_input("Latitude", -90.0, 90.0, key="lat", format="%.4f", step=0.01)
    lon = sb.number_input("Longitude", -180.0, 180.0, key="lon", format="%.4f", step=0.01)
    radius_nm = sb.slider("Search radius (NM)", 0.5, 25.0, 5.0, 0.5, key="radius")

    sb.subheader("Water temperature")
    use_wt = sb.checkbox("I know the water temperature", key="use_wt")
    wt_val = sb.number_input("Water temp (°F)", 30.0, 100.0, 70.0, 0.5, key="wt_val") if use_wt else None

    sb.subheader("Tide & light")
    now_utc = datetime.now(timezone.utc)
    moon_default = moon_phase_name(now_utc)
    moon_phase = sb.selectbox(
        "Moon phase", MOON_PHASES, index=MOON_PHASES.index(moon_default), key="moon"
    )
    tide_input = "Manual"
    tide_state_manual, tide_cycle_manual = "Slack", "Transitional"
    if not fresh:
        tide_input = sb.radio(
            "Tide input", ["Auto (NOAA predictions)", "Manual"], key="tide_input"
        )
        tide_state_manual = sb.selectbox(
            "Tide state (manual)", ["Incoming", "Outgoing", "Slack"], key="tide_state"
        )
        tide
