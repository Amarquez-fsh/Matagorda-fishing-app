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
    return 2
