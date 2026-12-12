"""Streamlit UI for the fishing intelligence prototype. Run: streamlit run app.py"""
from __future__ import annotations

from datetime import date, datetime, timezone
import math
import os
from typing import Any
import uuid

from PIL import ExifTags, Image
import folium
import numpy as np
import pandas as pd
import requests
import streamlit as st
from streamlit_folium import st_folium
from streamlit_js_eval import get_geolocation

from fishing import net
from fishing.astro import moon_phase_name, suggest_light_window, suggest_tide_cycle, sun_summary
from fishing.constants import DEFAULT_LAT, DEFAULT_LON, LIGHT_WINDOWS, MOON_PHASES, TIDE_CYCLES, WEATHER_PROVIDER
from fishing.forecast import WINDOWS, best_times, hourly_feeding, window_summary
from fishing.formatting import fmt_duration, fmt_hour, fmt_local, fmt_or_unavail, viewer_tz
from fishing.geo import cardinal, norm_deg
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
PHOTO_DIR = os.path.join(DATA_DIR, "photos")
CATCH_CSV = os.path.join(DATA_DIR, "catches.csv")
CATCH_COLS = [
    "catch_id",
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
    "photo_path",
]

BAIT_TYPES = [
    "Paddle tail",
    "Soft plastic jerkbait",
    "Topwater plug",
    "Spoon",
    "Popping cork + shrimp",
    "Live shrimp",
    "Live baitfish",
    "Cut bait",
    "Crankbait / spinnerbait",
    "Other",
]


def ensure_catch_store() -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(PHOTO_DIR, exist_ok=True)
    if not os.path.exists(CATCH_CSV):
        pd.DataFrame(columns=CATCH_COLS).to_csv(CATCH_CSV, index=False)


def load_catch_log() -> pd.DataFrame:
    ensure_catch_store()
    df = pd.read_csv(CATCH_CSV)
    changed = False
    for col in CATCH_COLS:
        if col not in df.columns:
            df[col] = "" if col in ("catch_id", "photo_path", "notes") else np.nan
            changed = True
    if not df.empty:
        missing_ids = df["catch_id"].isna() | (df["catch_id"].astype(str).str.strip() == "")
        if missing_ids.any():
            df.loc[missing_ids, "catch_id"] = [uuid.uuid4().hex[:10] for _ in range(int(missing_ids.sum()))]
            changed = True
    df = df[CATCH_COLS]
    if changed:
        df.to_csv(CATCH_CSV, index=False)
    return df


def save_uploaded_photo(uploaded: Any) -> str:
    if uploaded is None:
        return ""
    ensure_catch_store()
    uploaded.seek(0)
    ext = os.path.splitext(str(uploaded.name))[1].lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp"):
        ext = ".jpg"
    fname = f"{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}{ext}"
    fpath = os.path.join(PHOTO_DIR, fname)
    with open(fpath, "wb") as f:
        f.write(uploaded.read())
    return fpath


def append_catch_row(row: dict[str, Any]) -> None:
    df = load_catch_log()
    updated = pd.concat([df, pd.DataFrame([row])], ignore_index=True)
    updated.to_csv(CATCH_CSV, index=False)


def update_catch_row(catch_id: str, updated_fields: dict[str, Any]) -> None:
    df = load_catch_log()
    mask = df["catch_id"].astype(str) == str(catch_id)
    if mask.any():
        for k, v in updated_fields.items():
            if k in df.columns:
                df.loc[mask, k] = v
        df.to_csv(CATCH_CSV, index=False)


def delete_catch_row(catch_id: str) -> None:
    df = load_catch_log()
    mask = df["catch_id"].astype(str) == str(catch_id)
    if mask.any():
        for p in df.loc[mask, "photo_path"].dropna():
            p_str = str(p).strip()
            if p_str and os.path.exists(p_str):
                try:
                    os.remove(p_str)
                except OSError:
                    pass
        df = df[~mask].reset_index(drop=True)
        df.to_csv(CATCH_CSV, index=False)


def _exif_to_deg(vals: Any) -> float:
    d = float(vals[0])
    m = float(vals[1])
    s = float(vals[2])
    return d + (m / 60.0) + (s / 3600.0)


def extract_photo_meta(uploaded: Any) -> tuple[float | None, float | None, datetime | None]:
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


def fetch_photo_weather(lat: float, lon: float, dt: datetime | None) -> dict[str, float]:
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
        base = (
            "https://archive-api.open-meteo.com/v1/archive"
            if days_ago > 5
            else "https://api.open-meteo.com/v1/forecast"
        )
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


def score_catches_for_conditions(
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
    in_area = work[work["dist_nm"] <= max(radius_nm * 1.5, 15.0)].copy()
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

        cond_txt = ", ".join(w_desc) if w_desc else "Logged catch conditions"
        lure_txt = f"{top_color} {top_bait}".strip()
        note_txt = str(best_row["notes"] if pd.notna(best_row["notes"]) else "")
        reason_txt = (
            f"{top_sp} ({cnt} catch{'es' if cnt != 1 else ''}) · {final_score}% match · "
            f"Lure: {lure_txt} · Cond: {cond_txt}"
            + (f" · {note_txt}" if note_txt else "")
        )

        spots.append(
            {
                "lat": round(mean_lat, 4),
                "lon": round(mean_lon, 4),
                "score": final_score,
                "catches": cnt,
                "species": top_sp,
                "lure": lure_txt,
                "structure": f"Logged catch spot ({top_sp} · {lure_txt})",
                "depth_ft": "Logged",
                "dist_nm": round(d_nm, 1),
                "cardinal": cardinal(brg),
                "cond_summary": cond_txt,
                "notes": note_txt,
                "reason": reason_txt,
            }
        )

    spots.sort(key=lambda s: s["score"], reverse=True)
    return spots


def build_catches_only_map(
    df: pd.DataFrame,
    *,
    center_lat: float,
    center_lon: float,
) -> folium.Map:
    valid = df.copy()
    if not valid.empty:
        valid["lat"] = pd.to_numeric(valid["lat"], errors="coerce")
        valid["lon"] = pd.to_numeric(valid["lon"], errors="coerce")
        valid = valid.dropna(subset=["lat", "lon"])

    if not valid.empty:
        latest = valid.iloc[-1]
        map_lat = float(latest["lat"])
        map_lon = float(latest["lon"])
        zoom = 12
    else:
        map_lat = float(center_lat)
        map_lon = float(center_lon)
        zoom = 11

    fmap = folium.Map(location=[map_lat, map_lon], zoom_start=zoom, tiles=None, max_zoom=20)
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        attr="Imagery &copy; Esri, Maxar, Earthstar Geographics",
        name="Satellite",
        max_zoom=20,
        max_native_zoom=18,
    ).add_to(fmap)
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}",
        attr="Labels &copy; Esri",
        name="Place labels",
        overlay=True,
        control=True,
        max_zoom=20,
        max_native_zoom=18,
    ).add_to(fmap)

    for row in valid.itertuples():
        c_lat = float(row.lat)
        c_lon = float(row.lon)
        sp = str(row.species) if pd.notna(row.species) else "Catch"
        b_color = str(row.bait_color).strip() if pd.notna(row.bait_color) else ""
        b_type = str(row.bait_type).strip() if pd.notna(row.bait_type) else ""
        lure = f"{b_color} {b_type}".strip()
        ts = str(row.timestamp) if pd.notna(row.timestamp) else ""

        cond_parts = []
        if pd.notna(row.temp_f):
            cond_parts.append(f"{float(row.temp_f):.0f}°F")
        if pd.notna(row.wind_mph):
            wdir = cardinal(float(row.wind_dir_deg)) if pd.notna(row.wind_dir_deg) else ""
            cond_parts.append(f"{float(row.wind_mph):.0f} mph {wdir}".strip())
        if pd.notna(row.pressure_hpa):
            cond_parts.append(f"{float(row.pressure_hpa):.0f} hPa")
        cond_str = ", ".join(cond_parts)

        note_str = str(row.notes).strip() if pd.notna(row.notes) else ""
        popup_lines = [f"<b>{sp}</b>"]
        if ts:
            popup_lines.append(f"Time: {ts}")
        if lure:
            popup_lines.append(f"Lure/Bait: {lure}")
        if cond_str:
            popup_lines.append(f"Weather: {cond_str}")
        popup_lines.append(f"Coords: {c_lat:.5f}, {c_lon:.5f}")
        if note_str:
            popup_lines.append(f"Notes: {note_str}")

        folium.Marker(
            location=[c_lat, c_lon],
            tooltip=f"{sp} — {lure}" if lure else sp,
            popup=folium.Popup("<br>".join(popup_lines), max_width=300),
            icon=folium.Icon(color="blue", icon="fish", prefix="fa"),
        ).add_to(fmap)

    folium.LayerControl(collapsed=True).add_to(fmap)
    return fmap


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
    """Next 3 / 6 / 12 hours: feeding outlook and best times. Reuses the hourly Open-Meteo
    series, the NOAA tide predictions and the computed sun position already fetched above."""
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


def _parse_catch_dt(ts_val: Any) -> datetime:
    try:
        return datetime.strptime(str(ts_val).strip(), "%Y-%m-%d %H:%M")
    except Exception:
        return datetime.now()


def _poll_live_gps() -> tuple[float | None, float | None]:
    try:
        loc = get_geolocation(component_key="auto_live_gps")
        coords = (loc or {}).get("coords") if isinstance(loc, dict) else None
        if coords and "latitude" in coords and "longitude" in coords:
            glat = float(coords["latitude"])
            glon = float(coords["longitude"])
            st.session_state["live_gps_lat"] = glat
            st.session_state["live_gps_lon"] = glon
            if not st.session_state.get("gps_initialized"):
                st.session_state["lat"] = glat
                st.session_state["lon"] = glon
                st.session_state["gps_initialized"] = True
            return glat, glon
    except Exception:
        pass
    saved_lat = st.session_state.get("live_gps_lat")
    saved_lon = st.session_state.get("live_gps_lon")
    if saved_lat is not None and saved_lon is not None:
        return float(saved_lat), float(saved_lon)
    return None, None


def main() -> None:
    st.title("Saltwater & Freshwater Fishing Intelligence")
    st.caption(
        "Logged catch spot matcher + live weather/NOAA conditions. Weather and ocean model "
        "values come from Open-Meteo; tides and station water temperatures come from NOAA."
    )

    if "lat" not in st.session_state:
        st.session_state["lat"] = DEFAULT_LAT
    if "lon" not in st.session_state:
        st.session_state["lon"] = DEFAULT_LON

    live_lat, live_lon = _poll_live_gps()
    catch_df = load_catch_log()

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
    if live_lat is not None and live_lon is not None:
        sb.success(f"Live GPS active: {live_lat:.5f}, {live_lon:.5f}")
    else:
        sb.info("Allow browser location access to auto-track your live GPS.")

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
        tide_cycle_manual = sb.selectbox(
            "Tide cycle (manual)",
            TIDE_CYCLES,
            index=TIDE_CYCLES.index(suggest_tide_cycle(moon_phase)),
            key="tide_cycle",
        )
    light_input = sb.radio("Light input", ["Auto (sun position)", "Manual"], key="light_input")
    light_manual = sb.selectbox(
        "Light window (manual)",
        LIGHT_WINDOWS,
        index=LIGHT_WINDOWS.index(suggest_light_window(lon)),
        key="light",
    )
    clarity_level = sb.selectbox("Water clarity", ["Clear", "Stained / Choppy"], key="clarity")
    sb.caption(
        "Moon phase and sun position are computed. Clarity is your input. In Auto mode "
        "tides come from NOAA predictions and the light window from the sun's position; "
        "the manual boxes are used only in Manual mode or if Auto is unavailable."
    )

    sb.subheader("Catch Log Backup")
    export_cols = [c for c in CATCH_COLS if c != "photo_path"]
    sb.download_button(
        label="Download catches.csv",
        data=catch_df[export_cols].to_csv(index=False).encode("utf-8"),
        file_name="catches.csv",
        mime="text/csv",
        key="dl_catches_csv",
    )
    restore_file = sb.file_uploader("Restore / merge catches.csv", type=["csv"], key="ul_catches_csv")
    if restore_file is not None:
        incoming = pd.read_csv(restore_file)
        for col in CATCH_COLS:
            if col not in incoming.columns:
                incoming[col] = "" if col in ("catch_id", "photo_path", "notes") else np.nan
        missing_inc = incoming["catch_id"].isna() | (incoming["catch_id"].astype(str).str.strip() == "")
        if missing_inc.any():
            incoming.loc[missing_inc, "catch_id"] = [uuid.uuid4().hex[:10] for _ in range(int(missing_inc.sum()))]
        merged = pd.concat([catch_df, incoming[CATCH_COLS]], ignore_index=True).drop_duplicates(
            subset=["timestamp", "lat", "lon", "species"]
        )
        merged.to_csv(CATCH_CSV, index=False)
        sb.success("Catch log merged.")
        st.rerun()

    readings, errors = fetch_conditions(float(lat), float(lon))
    zone = check_zone(float(lat), float(lon), mode, saltwater_zone, force_salt)

    tide_info: dict[str, Any] | None = None
    if not fresh and zone["ok"]:
        noaa_readings, tide_info, noaa_errors = fetch_noaa(float(lat), float(lon), now_utc)
        readings.update(noaa_readings)
        errors.update(noaa_errors)
    val = {k: r.value for k, r in readings.items()}

    sun = sun_summary(float(lat), float(lon), now_utc)
    tz, tz_name = viewer_tz()
    trends: dict[str, Any] | None = None
    hourly: dict[str, Any] | None = None
    try:
        hourly = fetch_hourly(float(lat), float(lon))
        trends = compute_trends(hourly, now_utc)
    except Exception as e:
        errors["weather-trends"] = net.short_err(e)
    if light_input.startswith("Auto"):
        light_window, light_kind = sun["window"], "computed"
    else:
        light_window, light_kind = light_manual, "user-entered"

    if errors:
        st.warning(
            "Some data requests failed or returned nothing. Affected values are shown as "
            "'Unavailable' and left out of scoring (not replaced with defaults): "
            + "; ".join(f"{k}: {v}" for k, v in errors.items())
        )

    with st.expander("Log a catch from photo (uses live GPS & auto-fills weather)", expanded=False):
        photo_file = st.file_uploader(
            "Upload catch photo (JPG/JPEG/PNG)",
            type=["jpg", "jpeg", "png", "webp"],
            key="catch_photo_upload",
        )
        p_lat, p_lon, p_dt = None, None, None
        if photo_file is not None:
            st.image(photo_file, width=260)
            p_lat, p_lon, p_dt = extract_photo_meta(photo_file)

        if live_lat is not None and live_lon is not None:
            init_lat, init_lon = float(live_lat), float(live_lon)
            st.success(f"Catch location set to your live GPS ({init_lat:.5f}, {init_lon:.5f}).")
        elif p_lat is not None and p_lon is not None:
            init_lat, init_lon = float(p_lat), float(p_lon)
            st.info(f"Using photo GPS ({init_lat:.5f}, {init_lon:.5f}) since live browser GPS is unavailable.")
        else:
            init_lat, init_lon = float(lat), float(lon)
            st.info("Using current map coordinates (enable browser GPS for automatic live location).")

        init_dt = p_dt if p_dt is not None else datetime.now()
        auto_w = fetch_photo_weather(init_lat, init_lon, p_dt)

        with st.form("catch_log_form"):
            fc1, fc2, fc3 = st.columns(3)
            all_species = list(SPECIES_DB.keys())
            sp_idx = all_species.index(species_name) if species_name in all_species else 0
            c_species = fc1.selectbox("Species caught", all_species, index=sp_idx)
            c_bait_type = fc2.selectbox("Bait / lure type", BAIT_TYPES)
            c_bait_color = fc3.text_input("Bait / lure color", placeholder="e.g. Chartreuse, Morning Glory, Gold")

            fl1, fl2, fl3, fl4 = st.columns(4)
            c_lat = fl1.number_input("Catch Lat", value=init_lat, format="%.5f")
            c_lon = fl2.number_input("Catch Lon", value=init_lon, format="%.5f")
            c_date = fl3.date_input("Catch Date", value=init_dt.date())
            c_time = fl4.time_input("Catch Time", value=init_dt.time().replace(second=0, microsecond=0))

            fw1, fw2, fw3, fw4, fw5 = st.columns(5)
            c_temp = fw1.number_input("Air Temp (°F)", value=float(auto_w["temp_f"]), step=1.0)
            c_wind = fw2.number_input("Wind (mph)", value=float(auto_w["wind_mph"]), step=1.0)
            c_wdir = fw3.number_input("Wind Dir (°)", value=float(auto_w["wind_dir_deg"]), step=5.0)
            c_press = fw4.number_input("Pressure (hPa)", value=float(auto_w["pressure_hpa"]), step=1.0)
            c_cloud = fw5.number_input("Clouds (%)", value=float(auto_w["cloud_pct"]), step=5.0)

            c_notes = st.text_input("Notes (optional)", placeholder="e.g. Cold front wind on grass/oyster edge")
            save_btn = st.form_submit_button("Save catch & update map", type="primary")
            if save_btn:
                if not c_bait_color.strip():
                    st.error("Enter the bait or lure color.")
                else:
                    dt_full = datetime.combine(c_date, c_time)
                    saved_photo_path = save_uploaded_photo(photo_file)
                    final_lat = float(live_lat) if live_lat is not None else float(c_lat)
                    final_lon = float(live_lon) if live_lon is not None else float(c_lon)
                    append_catch_row(
                        {
                            "catch_id": uuid.uuid4().hex[:10],
                            "timestamp": dt_full.strftime("%Y-%m-%d %H:%M"),
                            "lat": round(final_lat, 5),
                            "lon": round(final_lon, 5),
                            "species": c_species,
                            "bait_type": c_bait_type,
                            "bait_color": c_bait_color.strip().title(),
                            "temp_f": float(c_temp),
                            "wind_mph": float(c_wind),
                            "wind_dir_deg": float(c_wdir) % 360.0,
                            "pressure_hpa": float(c_press),
                            "cloud_pct": float(c_cloud),
                            "notes": c_notes.strip(),
                            "photo_path": saved_photo_path,
                        }
                    )
                    st.success("Catch saved at your location and added to the map.")
                    st.rerun()

    st.subheader("Current conditions")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Air temp", fmt_or_unavail(val["air_temp_f"], "°F", ".0f"))
    wind_txt = (
        "Unavailable"
        if val["wind_speed_mph"] is None
        else f"{val['wind_speed_mph']:.0f} mph"
        + (f" {cardinal(val['wind_dir_deg'])}" if val["wind_dir_deg"] is not None else "")
    )
    c2.metric("Wind", wind_txt)
    c3.metric("Gusts", fmt_or_unavail(val["wind_gusts_mph"], "mph", ".0f"))
    c4.metric("Pressure", fmt_or_unavail(val["pressure_hpa"], "hPa", ".0f"))
    c5, c6, c7, c8 = st.columns(4)
    c5.metric("Cloud cover", fmt_or_unavail(val["cloud_cover_pct"], "%", ".0f"))
    c6.metric("Precip", fmt_or_unavail(val["precip_in"], "in", ".2f"))
    c7.metric("Sea surface temp (model)", fmt_or_unavail(val["sst_f"], "°F", ".0f"))
    c8.metric("Wave height (model)", fmt_or_unavail(val["wave_height_m"], "m"))

    getattr(st, zone["level"] if zone["level"] in ("success", "warning", "info") else "info")(
        zone["msg"]
    )
    if not zone["ok"]:
        st.stop()

    sim_conditions = st.toggle("Test custom / upcoming trip conditions", value=False, key="sim_cond")
    match_temp_f = val["air_temp_f"]
    match_wind_mph = val["wind_speed_mph"]
    match_wind_dir = val["wind_dir_deg"]
    match_pressure_hpa = val["pressure_hpa"]
    match_cloud_pct = val["cloud_cover_pct"]
    if sim_conditions:
        sc1, sc2, sc3, sc4, sc5 = st.columns(5)
        match_temp_f = sc1.slider("Temp (°F)", 30.0, 100.0, float(match_temp_f if match_temp_f is not None else 65.0))
        match_wind_mph = sc2.slider("Wind (mph)", 0.0, 40.0, float(match_wind_mph if match_wind_mph is not None else 18.0))
        match_wind_dir = sc3.slider("Wind Dir (°)", 0.0, 360.0, float(match_wind_dir if match_wind_dir is not None else 330.0))
        match_pressure_hpa = sc4.slider("Pressure (hPa)", 990.0, 1035.0, float(match_pressure_hpa if match_pressure_hpa is not None else 1020.0))
        match_cloud_pct = sc5.slider("Clouds (%)", 0.0, 100.0, float(match_cloud_pct if match_cloud_pct is not None else 40.0))

    st.subheader("Light")
    l1, l2, l3, l4 = st.columns(4)
    l1.metric("Light window", light_window)
    l2.metric("Sun angle", f"{sun['elevation_deg']:.0f}°")
    ns, nd = sun["next_sunrise"], sun["next_civil_dawn"]
    nss, ndu = sun["next_sunset"], sun["next_civil_dusk"]
    l3.metric("Next sunrise", fmt_local(ns, tz),
              None if ns is None else f"first light {fmt_local(nd, tz)}", delta_color="off")
    l4.metric("Next sunset", fmt_local(nss, tz),
              None if nss is None else f"last light {fmt_local(ndu, tz)}", delta_color="off")
    uv = trends["uv_index"] if trends else None
    vis = trends["visibility_mi"] if trends else None
    cl = val["cloud_cover_pct"]
    st.caption(
        f"Times shown in your browser time zone ({tz_name}). Sun position is computed from "
        f"date, time and location. Moon: {moon_phase}. "
        f"UV index: {'n/a' if uv is None else f'{uv:.0f}'}; visibility: "
        f"{'n/a' if vis is None else f'{vis:g} mi'}; cloud cover: "
        f"{'n/a' if cl is None else f'{cl:.0f}%'} (model values)."
    )

    st.subheader("Weather trends and outlook")
    if trends is None:
        st.info("Hourly trend data unavailable right now; trend analysis was skipped.")
    else:
        w1, w2, w3, w4 = st.columns(4)
        d3 = trends["pressure_d3"]
        w1.metric("Pressure trend", trends["pressure_label"],
                  None if d3 is None else f"{d3:+.1f} hPa / 3 h", delta_color="off")
        w2.metric("Wind steadiness (6 h)", trends["wind_steadiness"],
                  None if trends["wind_shift_past6"] is None
                  else f"{trends['wind_shift_past6']}° shift", delta_color="off")
        w3.metric("Rain past 24 h / 72 h",
                  f"{fmt_or_unavail(trends['rain_24h'], 'in', '.2f')} / "
                  f"{fmt_or_unavail(trends['rain_72h'], 'in', '.2f')}")
        o12 = trends["outlook"][12]
        w4.metric("Rain next 12 h", fmt_or_unavail(o12["rain_in"], "in", ".2f"))
        st.dataframe(
            [
                {
                    "Window": f"Next {k} h",
                    "Max wind (mph)": o["max_wind_mph"],
                    "Max gust (mph)": o["max_gust_mph"],
                    "Rain (in)": o["rain_in"],
                    "Pressure change (hPa)": o["pressure_change_hpa"],
                    "Temp change (°F)": o["temp_change_f"],
                }
                for k, o in trends["outlook"].items()
            ],
            width="stretch",
            hide_index=True,
        )
        st.caption(
            "Past hours are model analysis and future hours are model forecast (Open-Meteo), "
            f"valid {trends['valid_time']:%Y-%m-%d %H:%M} UTC. Front detection is a simple "
            "heuristic, not a forecaster's analysis."
        )

    if not fresh:
        st.subheader("Tides and measured water data (NOAA)")
        t1, t2, t3, t4 = st.columns(4)
        if tide_info:
            t1.metric("Tide stage", tide_info["state"])
            t2.metric(
                f"Next {tide_info['next_type'].lower()} tide",
                f"in {fmt_duration(tide_info['mins_to_next'])}",
                f"around {fmt_local(tide_info['next_time'], tz)}",
                delta_color="off",
            )
            t3.metric("Tide range", f"{tide_info['range_ft']:.1f} ft")
            t4.metric("Cycle (vs next 2 wks)", tide_info["cycle"].replace(" Tide", ""))
            st.caption(
                f"Predictions for {tide_info['station_name']} (#{tide_info['station_id']}), "
                f"{tide_info['distance_nm']:.0f} NM away. Tide stage is from predicted "
                "water level; current in passes and channels can turn later than the water "
                "level does. Spring/neap compares this tide's range with the next ~2 weeks."
            )
        else:
            t1.metric("Tide stage", "Unavailable")
            st.caption("No NOAA tide prediction available for this location right now.")
        mr1, mr2, mr3 = st.columns(3)
        for col, key, unit, fmt in (
            (mr1, "coops_wtmp_f", "°F", ".0f"),
            (mr2, "buoy_wtmp_f", "°F", ".0f"),
            (mr3, "buoy_wvht_m", "m", ".1f"),
        ):
            r = readings.get(key)
            label = {"coops_wtmp_f": "Water temp (tide station)",
                     "buoy_wtmp_f": "Water temp (buoy)",
                     "buoy_wvht_m": "Wave height (buoy)"}[key]
            col.metric(label, fmt_or_unavail(r.value if r else None, unit, fmt))
            if r and r.value is not None:
                col.caption(r.note)

    tide_source_note = ""
    if fresh:
        tide_state, tide_cycle = "N/A", "N/A"
    elif tide_input.startswith("Auto") and tide_info:
        tide_state, tide_cycle = tide_info["state"], tide_info["cycle"]
        tide_source_note = "NOAA prediction"
    else:
        tide_state, tide_cycle = tide_state_manual, tide_cycle_manual
        tide_source_note = "your manual selection"
        if tide_input.startswith("Auto"):
            st.warning("NOAA tide data unavailable: using your manual tide selections.")

    measured = [
        readings[k]
        for k in ("coops_wtmp_f", "buoy_wtmp_f")
        if k in readings and readings[k].value is not None
    ]
    measured.sort(key=lambda r: r.distance_nm if r.distance_nm is not None else 1e9)
    if use_wt and wt_val is not None:
        temp_f, temp_key, temp_note = float(wt_val), "USER", "Entered by you"
    elif not fresh and measured and (measured[0].distance_nm or 0) <= MAX_MEASURED_TEMP_NM:
        temp_f, temp_key = float(measured[0].value), "MEAS"
        temp_note = measured[0].note
    elif not fresh and val["sst_f"] is not None:
        temp_f, temp_key, temp_note = float(val["sst_f"]), "SST", "Model grid cell"
    elif val["air_temp_f"] is not None:
        temp_f, temp_key, temp_note = float(val["air_temp_f"]), "AIR", "Air temperature proxy"
    else:
        temp_f, temp_key, temp_note = None, "NONE", ""

    kind_for = {"USER": "user-entered", "MEAS": "measured", "SST": "modeled",
                "AIR": "estimated", "NONE": "unavailable"}
    extras = [
        Reading("Moon phase", None, moon_phase, "computed", "Mean synodic-month formula",
                note="Astronomical approximation"),
        Reading("Light window", None, light_window, light_kind,
                "Solar-position calculation" if light_kind == "computed" else "You",
                note="From sun elevation and time vs. solar noon" if light_kind == "computed"
                else "Your manual selection"),
        Reading("Sun elevation", sun["elevation_deg"], "°", "computed",
                "NOAA solar-calculator equations", timestamp=f"{now_utc:%Y-%m-%d %H:%M} UTC",
                grid_lat=float(lat), grid_lon=float(lon)),
        Reading("Water clarity", None, clarity_level, "user-entered", "You"),
        Reading("Water temperature used in scoring", temp_f, "°F", kind_for[temp_key],
                "You" if temp_key == "USER" else "see note",
                note=f"{TEMP_SOURCE_LABEL[temp_key]}. {temp_note}"),
    ]
    if not fresh:
        if tide_source_note == "NOAA prediction" and tide_info:
            prov = (f"NOAA CO-OPS predictions, {tide_info['station_name']} "
                    f"(#{tide_info['station_id']})")
            extras += [
                Reading("Tide stage", None, tide_state, "forecast", prov,
                        distance_nm=tide_info["distance_nm"],
                        note="Derived from predicted high/low times"),
                Reading("Tide cycle", None, tide_cycle, "forecast", prov,
                        distance_nm=tide_info["distance_nm"],
                        note=f"Range {tide_info['range_ft']} ft vs "
                             f"{tide_info['mean_range_ft']} ft mean (ratio {tide_info['ratio']})"),
            ]
        else:
            extras += [
                Reading("Tide stage", None, tide_state, "user-entered", "You"),
                Reading("Tide cycle", None, tide_cycle, "user-entered", "You"),
            ]
    if trends:
        t_ts = f"{trends['valid_time']:%Y-%m-%d %H:%M} UTC"
        for label, value, unit, kind in (
            ("Pressure change, past 3 h", trends["pressure_d3"], "hPa", "modeled"),
            ("Pressure change, past 24 h", trends["pressure_d24"], "hPa", "modeled"),
            ("Pressure change, next 6 h", trends["pressure_f6"], "hPa", "forecast"),
            ("Rain, past 24 h", trends["rain_24h"], "in", "modeled"),
            ("Rain, past 48 h", trends["rain_48h"], "in", "modeled"),
            ("Rain, past 72 h", trends["rain_72h"], "in", "modeled"),
            ("Rain, next 12 h", trends["outlook"][12]["rain_in"], "in", "forecast"),
            ("Wind direction steadiness (0-1)", trends["wind_r"], "", "computed"),
            ("UV index", trends["uv_index"], "", "modeled"),
            ("Solar radiation", trends["solar_wm2"], "W/m2", "modeled"),
            ("Visibility", trends["visibility_mi"], "mi", "modeled"),
        ):
            extras.append(Reading(label, value, unit, kind if value is not None else "unavailable",
                                  WEATHER_PROVIDER, timestamp=t_ts,
                                  grid_lat=float(lat), grid_lon=float(lon)))
    with st.expander("Data quality: where every value comes from"):
        st.dataframe(data_quality_rows(readings, extras), width="stretch", hide_index=True)

    key_vars = ["wind_speed_mph", "wind_dir_deg", "wind_gusts_mph", "cloud_cover_pct",
                "precip_in", "pressure_hpa"]
    if not fresh:
        key_vars += ["wave_height_m", "ocean_current_kts", "sst_f"]
    completeness = sum(val.get(k) is not None for k in key_vars) / len(key_vars)

    common = dict(
        profile=profile,
        zone_type=zone["zone"],
        temp_f=temp_f,
        wind_mph=val["wind_speed_mph"],
        gusts_mph=val["wind_gusts_mph"],
        wind_dir=val["wind_dir_deg"],
        cloud_pct=val["cloud_cover_pct"],
        precip_in=val["precip_in"],
        pressure_hpa=val["pressure_hpa"],
        tide_state=tide_state,
        tide_cycle=tide_cycle,
        moon_phase=moon_phase,
        light_window=light_window,
    )
    fallback_spots = generate_all_candidate_spots(
        center_lat=float(lat), center_lon=float(lon), radius_nm=float(radius_nm), **common
    )
    summary = summarize_species(
        spots=fallback_spots,
        temp_source=temp_key,
        clarity_level=clarity_level,
        data_completeness=completeness,
        forecast_window="Now (current conditions)",
        context_notes=trend_notes(trends) if trends else [],
        **common,
    )

    learned_spots = score_catches_for_conditions(
        catch_df,
        center_lat=float(lat),
        center_lon=float(lon),
        radius_nm=float(radius_nm),
        species_name=species_name,
        target_temp_f=match_temp_f,
        target_wind_mph=match_wind_mph,
        target_wind_dir=match_wind_dir,
        target_pressure_hpa=match_pressure_hpa,
        target_cloud_pct=match_cloud_pct,
    )

    using_learned = len(learned_spots) > 0

    if not summary["zone_ok"]:
        st.warning(
            f"{profile.common_name} is mainly a {profile.category.lower()} species, which "
            f"is a poor match for '{zone['zone']}'. Scores are reduced. Change the water "
            "type if that is wrong."
        )

    left, right = st.columns([3, 2])

    with left:
        st.subheader("Logged catches map")
        fmap = build_catches_only_map(
            catch_df,
            center_lat=float(lat),
            center_lon=float(lon),
        )
        st_folium(fmap, height=560, use_container_width=True, returned_objects=[])
        if catch_df.empty:
            st.caption("No catches logged yet. Log a catch above to place a marker on this map.")
        else:
            st.caption(f"Showing only your {len(catch_df)} logged catch(es). Click any pin for catch details.")

    with right:
        st.subheader(profile.common_name)
        st.caption(f"{profile.scientific_name} · {profile.category}")

        m1, m2, m3 = st.columns(3)
        hs = summary["habitat_suitability"]
        m1.metric("Habitat fit", "Unknown" if hs is None else f"{hs}%")
        m2.metric("Feeding", f"{summary['feeding_activity']}% ({summary['activity_label']})")
        m3.metric("Confidence", f"{summary['confidence']}%")

        if using_learned:
            top = learned_spots[0]
            st.markdown(
                f"**Top condition match:** {top['cardinal']} of center, {top['dist_nm']} NM "
                f"({top['lat']:.4f}, {top['lon']:.4f}) — **Match: {top['score']}%** across "
                f"{top['catches']} logged catch(es) in {top['cond_summary']}."
            )
            st.markdown(f"**Logged lure that worked here:** **{top['lure']}**")
            if top["notes"]:
                st.caption(f"Catch note: {top['notes']}")

        st.markdown(
            "**Recommended tackle**" + (" (stained / windy)" if summary["is_stained"] else " (clear)")
        )
        t = summary["tackle"]
        st.markdown(
            f"- **Lure/bait:** {t['bait_lure']}\n"
            f"- **Color:** {t['color']}\n"
            f"- **Size/weight:** {t['size_weight']}\n"
            f"- **Presentation:** {t['presentation']}"
        )

        st.markdown("**Why**")
        for line in summary["why"]:
            st.markdown(f"- {line}")

    if using_learned:
        st.subheader("Condition-matched spots from your catches")
        st.dataframe(
            [
                {
                    "Rank": i,
                    "Match %": sp["score"],
                    "Species": sp["species"],
                    "Bait / Lure": sp["lure"],
                    "Catches": sp["catches"],
                    "Logged Conditions": sp["cond_summary"],
                    "Direction": sp["cardinal"],
                    "Distance (NM)": sp["dist_nm"],
                    "Lat": sp["lat"],
                    "Lon": sp["lon"],
                }
                for i, sp in enumerate(learned_spots[:5], start=1)
            ],
            width="stretch",
            hide_index=True,
        )

    if not catch_df.empty:
        with st.expander(f"Logged catch history ({len(catch_df)} catches) — View, Edit, or Delete", expanded=False):
            sorted_catches = catch_df.sort_values("timestamp", ascending=False).reset_index(drop=True)
            display_cols = [
                "timestamp",
                "species",
                "bait_color",
                "bait_type",
                "lat",
                "lon",
                "temp_f",
                "wind_mph",
                "pressure_hpa",
                "notes",
            ]
            st.dataframe(sorted_catches[display_cols], width="stretch", hide_index=True)

            st.markdown("#### View, Edit, or Delete a Catch")
            catch_ids = sorted_catches["catch_id"].astype(str).tolist()
            label_map = {
                str(r.catch_id): f"{r.timestamp} — {r.species} ({r.bait_color} {r.bait_type}) @ ({r.lat:.4f}, {r.lon:.4f})"
                for r in sorted_catches.itertuples()
            }
            selected_id = st.selectbox(
                "Select a logged catch",
                catch_ids,
                format_func=lambda cid: label_map.get(cid, cid),
                key="manage_catch_select",
            )
            sel_row = sorted_catches[sorted_catches["catch_id"].astype(str) == selected_id].iloc[0]

            view_col, edit_col = st.columns([1, 2])
            with view_col:
                st.markdown("**Catch Details**")
                p_path = str(sel_row["photo_path"]).strip() if pd.notna(sel_row["photo_path"]) else ""
                if p_path and os.path.exists(p_path):
                    st.image(p_path, width=260)
                else:
                    st.caption("No photo saved for this catch.")
                st.markdown(
                    f"- **Date/Time:** {sel_row['timestamp']}\n"
                    f"- **Species:** {sel_row['species']}\n"
                    f"- **Lure/Bait:** {sel_row['bait_color']} {sel_row['bait_type']}\n"
                    f"- **Location:** {float(sel_row['lat']):.5f}, {float(sel_row['lon']):.5f}\n"
                    f"- **Conditions:** {float(sel_row['temp_f']):.0f}°F, "
                    f"{float(sel_row['wind_mph']):.0f} mph wind ({float(sel_row['wind_dir_deg']):.0f}°), "
                    f"{float(sel_row['pressure_hpa']):.0f} hPa, {float(sel_row['cloud_pct']):.0f}% clouds"
                )
                if pd.notna(sel_row["notes"]) and str(sel_row["notes"]).strip():
                    st.caption(f"Notes: {sel_row['notes']}")

                if st.button("Delete this catch", type="secondary", key=f"del_btn_{selected_id}"):
                    delete_catch_row(selected_id)
                    st.success("Catch deleted and map updated.")
                    st.rerun()

            with edit_col:
                st.markdown("**Edit Catch Info**")
                sel_dt = _parse_catch_dt(sel_row["timestamp"])
                all_sp = list(SPECIES_DB.keys())
                cur_sp = str(sel_row["species"])
                if cur_sp not in all_sp:
                    all_sp = [cur_sp] + all_sp
                cur_bt = str(sel_row["bait_type"])
                bt_opts = BAIT_TYPES if cur_bt in BAIT_TYPES else [cur_bt] + BAIT_TYPES

                with st.form(f"edit_catch_form_{selected_id}"):
                    ec1, ec2, ec3 = st.columns(3)
                    e_species = ec1.selectbox("Species", all_sp, index=all_sp.index(cur_sp))
                    e_bait_type = ec2.selectbox("Bait / lure type", bt_opts, index=bt_opts.index(cur_bt))
                    e_bait_color = ec3.text_input(
                        "Bait / lure color",
                        value="" if pd.isna(sel_row["bait_color"]) else str(sel_row["bait_color"]),
                    )

                    el1, el2, el3, el4 = st.columns(4)
                    e_lat = el1.number_input("Lat", value=float(sel_row["lat"]), format="%.5f")
                    e_lon = el2.number_input("Lon", value=float(sel_row["lon"]), format="%.5f")
                    e_date = el3.date_input("Date", value=sel_dt.date())
                    e_time = el4.time_input("Time", value=sel_dt.time().replace(second=0, microsecond=0))

                    ew1, ew2, ew3, ew4, ew5 = st.columns(5)
                    e_temp = ew1.number_input(
                        "Temp (°F)",
                        value=float(sel_row["temp_f"]) if pd.notna(sel_row["temp_f"]) else 70.0,
                        step=1.0,
                    )
                    e_wind = ew2.number_input(
                        "Wind (mph)",
                        value=float(sel_row["wind_mph"]) if pd.notna(sel_row["wind_mph"]) else 10.0,
                        step=1.0,
                    )
                    e_wdir = ew3.number_input(
                        "Wind Dir (°)",
                        value=float(sel_row["wind_dir_deg"]) if pd.notna(sel_row["wind_dir_deg"]) else 135.0,
                        step=5.0,
                    )
                    e_press = ew4.number_input(
                        "Pressure (hPa)",
                        value=float(sel_row["pressure_hpa"]) if pd.notna(sel_row["pressure_hpa"]) else 1015.0,
                        step=1.0,
                    )
                    e_cloud = ew5.number_input(
                        "Clouds (%)",
                        value=float(sel_row["cloud_pct"]) if pd.notna(sel_row["cloud_pct"]) else 25.0,
                        step=5.0,
                    )

                    e_notes = st.text_input(
                        "Notes",
                        value="" if pd.isna(sel_row["notes"]) else str(sel_row["notes"]),
                    )
                    e_photo = st.file_uploader(
                        "Replace photo (optional)",
                        type=["jpg", "jpeg", "png", "webp"],
                        key=f"edit_photo_{selected_id}",
                    )

                    if st.form_submit_button("Save changes", type="primary"):
                        if not e_bait_color.strip():
                            st.error("Enter the bait or lure color.")
                        else:
                            new_photo_path = (
                                "" if pd.isna(sel_row["photo_path"]) else str(sel_row["photo_path"]).strip()
                            )
                            if e_photo is not None:
                                if new_photo_path and os.path.exists(new_photo_path):
                                    try:
                                        os.remove(new_photo_path)
                                    except OSError:
                                        pass
                                new_photo_path = save_uploaded_photo(e_photo)

                            new_dt = datetime.combine(e_date, e_time)
                            update_catch_row(
                                selected_id,
                                {
                                    "timestamp": new_dt.strftime("%Y-%m-%d %H:%M"),
                                    "lat": round(float(e_lat), 5),
                                    "lon": round(float(e_lon), 5),
                                    "species": e_species,
                                    "bait_type": e_bait_type,
                                    "bait_color": e_bait_color.strip().title(),
                                    "temp_f": float(e_temp),
                                    "wind_mph": float(e_wind),
                                    "wind_dir_deg": float(e_wdir) % 360.0,
                                    "pressure_hpa": float(e_press),
                                    "cloud_pct": float(e_cloud),
                                    "notes": e_notes.strip(),
                                    "photo_path": new_photo_path,
                                },
                            )
                            st.success("Catch updated.")
                            st.rerun()

    forecast_section(
        profile=profile,
        hourly=hourly,
        lat=float(lat),
        lon=float(lon),
        moon_phase=moon_phase,
        fresh=fresh,
        tide_info=tide_info,
        tide_manual=not fresh and tide_input.startswith("Manual"),
        light_manual=not light_input.startswith("Auto"),
        now_utc=now_utc,
        tz=tz,
        tz_name=tz_name,
    )


main()
