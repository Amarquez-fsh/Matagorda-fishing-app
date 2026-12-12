from __future__ import annotations

from datetime import date, datetime
import math
import os
from typing import Any

from PIL import ExifTags, Image
import numpy as np
import pandas as pd
import requests
import streamlit as st
from streamlit_folium import st_folium

from fishing.constants import DEFAULT_LAT, DEFAULT_LON
from fishing.geo import cardinal, norm_deg, offset_nm
from fishing.mapview import build_map
from fishing.species import SPECIES_DB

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


def ensure_catch_store() -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    if not os.path.exists(CATCH_CSV):
        pd.DataFrame(columns=CATCH_COLS).to_csv(CATCH_CSV, index=False)


def load_catch_log() -> pd.DataFrame:
    ensure_catch_store()
    df = pd.read_csv(CATCH_CSV)
    for col in CATCH_COLS:
        if col not in df.columns:
            df[col] = np.nan
    return df[CATCH_COLS]


def append_catch_row(row: dict[str, Any]) -> None:
    df = load_catch_log()
    updated = pd.concat([df, pd.DataFrame([row])], ignore_index=True)
    updated.to_csv(CATCH_CSV, index=False)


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
    species_filter: str,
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

    if species_filter != "All":
        pool = in_area[in_area["species"].astype(str).str.lower() == species_filter.lower()].copy()
    else:
        pool = in_area.copy()

    if pool.empty:
        return []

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

        scores.append(round(min(99.5, max(5.0, sim)), 1))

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
                "notes": str(best_row["notes"] if pd.notna(best_row["notes"]) else ""),
            }
        )

    spots.sort(key=lambda s: s["score"], reverse=True)
    return spots


def learned_heat_points(learned_spots: list[dict[str, Any]]) -> list[list[float]]:
    pts: list[list[float]] = []
    for sp in learned_spots:
        w = max(0.2, min(1.0, sp["score"] / 100.0))
        pts.append([sp["lat"], sp["lon"], round(w, 3)])
        for idx in range(3):
            n_lat, n_lon = offset_nm(sp["lat"], sp["lon"], 0.08 + idx * 0.03, idx * 120.0)
            pts.append([n_lat, n_lon, round(max(0.15, w * 0.7), 3)])
    return pts


def render_catch_page() -> None:
    st.title("Catch Log & Condition-Matched Spots")
    st.caption(
        "Upload a catch photo to auto-fill GPS coordinates, timestamp, and historical weather. "
        "Only select the species and bait/lure type and color."
    )

    center_lat = float(st.session_state.get("lat", DEFAULT_LAT))
    center_lon = float(st.session_state.get("lon", DEFAULT_LON))
    radius_nm = float(st.session_state.get("radius", 10.0))

    catch_df = load_catch_log()

    sb = st.sidebar
    sb.header("Catch Log Backup")
    csv_bytes = catch_df.to_csv(index=False).encode("utf-8")
    sb.download_button(
        label="Download catches.csv",
        data=csv_bytes,
        file_name="catches.csv",
        mime="text/csv",
        key="dl_catches_csv",
    )
    restore_file = sb.file_uploader("Restore / merge catches.csv", type=["csv"], key="ul_catches_csv")
    if restore_file is not None:
        incoming = pd.read_csv(restore_file)
        merged = pd.concat([catch_df, incoming], ignore_index=True).drop_duplicates(
            subset=["timestamp", "lat", "lon", "species"]
        )
        merged.to_csv(CATCH_CSV, index=False)
        sb.success("Catch log merged.")
        st.rerun()

    tab_log, tab_spots, tab_table = st.tabs(
        ["Log Catch from Photo", "Recommended Spots by Weather", "All Logged Catches"]
    )

    with tab_log:
        photo_file = st.file_uploader(
            "Upload original catch photo (JPG/JPEG/PNG)",
            type=["jpg", "jpeg", "png"],
            key="catch_page_photo",
        )
        p_lat, p_lon, p_dt = None, None, None
        if photo_file is not None:
            st.image(photo_file, width=300)
            p_lat, p_lon, p_dt = extract_photo_meta(photo_file)
            if p_lat is not None and p_dt is not None:
                st.success(f"Auto-filled GPS ({p_lat:.5f}, {p_lon:.5f}) and timestamp ({p_dt:%Y-%m-%d %H:%M}).")
            elif p_dt is not None:
                st.warning("Timestamp found in photo, but GPS tags were stripped. Confirm coordinates below.")
            else:
                st.warning("No EXIF GPS or timestamp found in image. Confirm location and time below.")

        init_lat = float(p_lat) if p_lat is not None else center_lat
        init_lon = float(p_lon) if p_lon is not None else center_lon
        init_dt = p_dt if p_dt is not None else datetime.now()
        auto_w = fetch_photo_weather(init_lat, init_lon, p_dt)

        with st.form("catch_page_form"):
            st.markdown("#### 1. Species & Tackle (Your Input)")
            t1, t2, t3 = st.columns(3)
            species_list = list(SPECIES_DB.keys())
            default_sp = st.session_state.get("species", species_list[0])
            sp_idx = species_list.index(default_sp) if default_sp in species_list else 0
            c_species = t1.selectbox("Species caught", species_list, index=sp_idx)
            c_bait_type = t2.selectbox(
                "Bait / lure type",
                [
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
                ],
            )
            c_bait_color = t3.text_input(
                "Bait / lure color",
                placeholder="e.g. Chartreuse, Morning Glory, Gold",
            )

            st.markdown("#### 2. Auto-Filled Location, Time & Weather")
            l1, l2, l3, l4 = st.columns(4)
            c_lat = l1.number_input("Latitude", value=init_lat, format="%.5f")
            c_lon = l2.number_input("Longitude", value=init_lon, format="%.5f")
            c_date = l3.date_input("Date", value=init_dt.date())
            c_time = l4.time_input("Time", value=init_dt.time().replace(second=0, microsecond=0))

            w1, w2, w3, w4, w5 = st.columns(5)
            c_temp = w1.number_input("Air Temp (°F)", value=float(auto_w["temp_f"]), step=1.0)
            c_wind = w2.number_input("Wind (mph)", value=float(auto_w["wind_mph"]), step=1.0)
            c_wdir = w3.number_input("Wind Dir (°)", value=float(auto_w["wind_dir_deg"]), step=5.0)
            c_press = w4.number_input("Pressure (hPa)", value=float(auto_w["pressure_hpa"]), step=1.0)
            c_cloud = w5.number_input("Clouds (%)", value=float(auto_w["cloud_pct"]), step=5.0)

            c_notes = st.text_input("Notes (optional)", placeholder="e.g. Cold front north wind along grass edge")
            submitted = st.form_submit_button("Save Catch & Update Algorithm", type="primary")
            if submitted:
                if not c_bait_color.strip():
                    st.error("Enter the bait or lure color before saving.")
                else:
                    dt_full = datetime.combine(c_date, c_time)
                    append_catch_row(
                        {
                            "timestamp": dt_full.strftime("%Y-%m-%d %H:%M"),
                            "lat": round(float(c_lat), 5),
                            "lon": round(float(c_lon), 5),
                            "species": c_species,
                            "bait_type": c_bait_type,
                            "bait_color": c_bait_color.strip().title(),
                            "temp_f": float(c_temp),
                            "wind_mph": float(c_wind),
                            "wind_dir_deg": float(c_wdir) % 360.0,
                            "pressure_hpa": float(c_press),
                            "cloud_pct": float(c_cloud),
                            "notes": c_notes.strip(),
                        }
                    )
                    st.success("Catch saved to data/catches.csv and spot algorithm updated.")
                    st.rerun()

    with tab_spots:
        live_w = fetch_photo_weather(center_lat, center_lon, None)
        use_custom = st.toggle("Test custom / upcoming trip conditions", value=False, key="catch_page_sim")

        target_temp = live_w["temp_f"]
        target_wind = live_w["wind_mph"]
        target_dir = live_w["wind_dir_deg"]
        target_press = live_w["pressure_hpa"]
        target_cloud = live_w["cloud_pct"]

        if use_custom:
            sc1, sc2, sc3, sc4, sc5 = st.columns(5)
            target_temp = sc1.slider("Temp (°F)", 30.0, 100.0, float(target_temp))
            target_wind = sc2.slider("Wind (mph)", 0.0, 40.0, float(target_wind))
            target_dir = sc3.slider("Wind Dir (°)", 0.0, 360.0, float(target_dir))
            target_press = sc4.slider("Pressure (hPa)", 990.0, 1035.0, float(target_press))
            target_cloud = sc5.slider("Clouds (%)", 0.0, 100.0, float(target_cloud))
        else:
            mc1, mc2, mc3, mc4, mc5 = st.columns(5)
            mc1.metric("Live Air Temp", f"{target_temp:.0f} °F")
            mc2.metric("Live Wind", f"{target_wind:.0f} mph {cardinal(target_dir)}")
            mc3.metric("Wind Dir", f"{target_dir:.0f}°")
            mc4.metric("Pressure", f"{target_press:.0f} hPa")
            mc5.metric("Cloud Cover", f"{target_cloud:.0f}%")

        logged_species = ["All"] + sorted(catch_df["species"].dropna().astype(str).unique().tolist())
        sp_filter = st.selectbox("Filter by species", logged_species, key="catch_page_sp_filter")

        ranked = score_catches_for_conditions(
            catch_df,
            center_lat=center_lat,
            center_lon=center_lon,
            radius_nm=radius_nm,
            species_filter=sp_filter,
            target_temp_f=target_temp,
            target_wind_mph=target_wind,
            target_wind_dir=target_dir,
            target_pressure_hpa=target_press,
            target_cloud_pct=target_cloud,
        )

        if not ranked:
            st.info("No logged catches match this filter yet. Log a catch photo first to train your spot rankings.")
        else:
            top_spot = ranked[0]
            st.success(
                f"Top spot: {top_spot['cardinal']} ({top_spot['lat']:.4f}, {top_spot['lon']:.4f}) — "
                f"{top_spot['score']}% condition match · Best lure: {top_spot['lure']}"
            )
            fmap = build_map(
                lat=top_spot["lat"],
                lon=top_spot["lon"],
                radius_nm=radius_nm,
                heat_points=learned_heat_points(ranked),
                top_spots=ranked[:5],
            )
            st_folium(fmap, height=500, use_container_width=True, returned_objects=[])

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
                        "Notes": sp["notes"],
                    }
                    for i, sp in enumerate(ranked, start=1)
                ],
                width="stretch",
                hide_index=True,
            )

    with tab_table:
        if catch_df.empty:
            st.info("No catches logged yet.")
        else:
            st.dataframe(catch_df.sort_values("timestamp", ascending=False), width="stretch", hide_index=True)
