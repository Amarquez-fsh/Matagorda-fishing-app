import math
import folium
from folium.plugins import HeatMap
import requests
import streamlit as st
from streamlit_folium import st_folium
from streamlit_js_eval import get_geolocation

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
    lat: float
