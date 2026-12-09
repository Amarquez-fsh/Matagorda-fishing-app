import math
import folium
from folium.plugins import HeatMap
import requests
import streamlit as st
from streamlit_folium import st_folium

st.set_page_config(
    page_title="Matagorda Bay Tactical Fishing Map",
    layout="wide",
    initial_sidebar_state="expanded",
)

HARBOR_LAT = 28.6943
HARBOR_LON = -95.9681

SPOT_CANDIDATES = [
    {
        "lat": 28.6780,
        "lon": -95.9840,
        "habitat": "leeward_flat",
        "wind_range": (12.0, 35.0),
        "tides": ["Incoming", "Outgoing", "Slack"],
        "note": "Protected flat/grass edge; holds calmer water when wind picks up.",
    },
    {
        "lat": 28.6540,
        "lon": -95.9410,
        "habitat": "deep_edge",
        "wind_range": (0.0, 18.0),
        "tides": ["Incoming", "Outgoing", "Slack"],
        "note": "Deeper channel transition; best when wind is light-to-moderate.",
    },
    {
        "lat": 28.6160,
        "lon": -95.9650,
        "habitat": "current_cut",
        "wind_range": (0.0, 24.0),
        "tides": ["Incoming", "Outgoing"],
        "note": "Moving-water cut/pass; concentrates bait and predator fish.",
    },
    {
        "lat": 28.6640,
        "lon": -95.9560,
        "habitat": "shell_drift",
        "wind_range": (4.0, 20.0),
        "tides": ["Incoming", "Outgoing"],
        "note": "Shell/drift zone; productive across moderate wind speeds.",
    },
    {
        "lat": 28.6350,
        "lon": -95.9780,
        "habitat": "back_bay_flat",
        "wind_range": (8.0, 28.0),
        "tides": ["Incoming", "Slack"],
        "note": "Sheltered bay margin; good option when open-bay chop builds.",
    },
    {
        "lat": 28.6450,
        "lon": -95.9320,
        "habitat": "open_shell_reef",
        "wind_range": (0.0, 15.0),
        "tides": ["Incoming", "Outgoing", "Slack"],
        "note": "Exposed shell/reef structure; strong in light wind and clean water.",
    },
    {
        "lat": 28.6240,
        "lon": -95.9520,
        "habitat": "marsh_drain",
        "wind_range": (0.0, 22.0),
        "tides": ["Outgoing"],
        "note": "Draining marsh/bayou mouth; pushes bait out on falling tides.",
    },
]


def calculate_nautical_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, [lat1, lon1, lat2, lon2])
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    )
    c = 2 * math.asin(math.sqrt(a))
    return round(c * 3440.065, 1)


@st.cache_data(ttl=1800)
def fetch_current_conditions(lat: float, lon: float) -> dict:
    default_data = {
        "temperature": 72.0,
        "windspeed": 10.0,
        "winddirection": 135.0,
    }
    try:
        url = (
            f"https://api.open-meteo.com/v1/forecast"
            f"?latitude={lat}&longitude={lon}&current_weather=true"
        )
        res = requests.get(url, timeout=6)
        res.raise_for_status()
        current = res.json().get("current_weather", {})
        return {
            "temperature": float(current.get("temperature", default_data["temperature"])),
            "windspeed": float(current.get("windspeed", default_data["windspeed"])),
            "winddirection": float(
                current.get("winddirection", default_data["winddirection"])
            ),
        }
    except Exception:
        return default_data


def build_species_heatmap(
    species: str,
    lat: float,
    lon: float,
    wind_mph: float,
    tide_state: str,
) -> list[list[float]]:
    d_lat = lat - HARBOR_LAT
    d_lon = lon - HARBOR_LON
    wind_boost = 1.25 if wind_mph >= 15.0 else 1.0
    tide_boost = 1.15 if tide_state != "Slack" else 0.9

    if species == "Redfish":
        raw_points = [
            (28.680, -95.985, 0.95 * wind_boost),
            (28.672, -95.974, 0.80 * wind_boost),
            (28.636, -95.979, 0.75 * wind_boost),
            (28.624, -95.952, 0.85 * tide_boost),
            (28.617, -95.964, 0.70 * tide_boost),
            (28.669, -95.961, 0.65),
        ]
    elif species == "Speckled Trout":
        raw_points = [
            (28.655, -95.942, 0.95 * tide_boost),
            (28.664, -95.955, 0.85),
            (28.645, -95.932, 0.80),
            (28.642, -95.950, 0.72),
            (28.622, -95.958, 0.65 * tide_boost),
            (28.659, -95.948, 0.60),
        ]
    elif species == "Flounder":
        raw_points = [
            (28.616, -95.966, 0.95 * tide_boost),
            (28.624, -95.952, 0.85 * tide_boost),
            (28.649, -95.945, 0.75),
            (28.668, -95.968, 0.65),
            (28.630, -95.972, 0.60),
        ]
    elif species == "Bait & Current Zones":
        raw_points = [
            (28.616, -95.965, 0.95 * tide_boost),
            (28.624, -95.952, 0.90 * tide_boost),
            (28.654, -95.941, 0.80 * tide_boost),
            (28.664, -95.956, 0.75),
            (28.645, -95.932, 0.70),
        ]
    else:
        raw_points = [
            (28.678, -95.984, 0.92 * wind_boost),
            (28.635, -95.978, 0.85 * wind_boost),
            (28.664, -95.956, 0.78),
            (28.654, -95.941, 0.72),
            (28.616, -95.965, 0.80 * tide_boost),
        ]

    return [
        [p_lat + d_lat, p_lon + d_lon, min(1.0, round(p_weight, 3))]
        for p_lat, p_lon
