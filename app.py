import math
import folium
from folium.plugins import HeatMap
import requests
import streamlit as st
from streamlit_folium import st_folium

# Page Configuration
st.set_page_config(
    page_title="Matagorda Bay Tactical Fishing Map",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# Launch Site / Default Fishing Area Coordinates (Matagorda Harbor)
HARBOR_LAT = 28.6943
HARBOR_LON = -95.9681

# Candidate fishing areas around Matagorda Bay (no text spot list rendered—shown on map)
SPOT_CANDIDATES = [
    {
        "lat": 28.6780,
        "lon": -95.9840,
        "habitat": "leeward_flat",
        "wind_range": (12.0, 35.0),
        "note": "Protected flat/grass edge; holds calmer water when wind picks up.",
    },
    {
        "lat": 28.6540,
        "lon": -95.9410,
        "habitat": "deep_edge",
        "wind_range": (0.0, 18.0),
        "note": "Deeper channel transition; best when wind is light-to-moderate.",
    },
    {
        "lat": 28.6160,
        "lon": -95.9650,
        "habitat": "current_cut",
        "wind_range": (0.0, 24.0),
        "note": "Moving-water cut/pass; concentrates bait and predator fish.",
    },
    {
        "lat": 28.6640,
        "lon": -95.9560,
        "habitat": "shell_drift",
        "wind_range": (4.0, 20.0),
        "note": "Shell/drift zone; productive across moderate wind speeds.",
    },
    {
        "lat": 28.6350,
        "lon": -95.9780,
        "habitat": "back_bay_flat",
        "wind_range": (8.0, 28.0),
        "note": "Sheltered bay margin; good option when open-bay chop builds.",
    },
]


def calculate_nautical_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculates approximate distance in nautical miles between two coordinates."""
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
    """Fetches current weather/wind data from Open-Meteo with safe fallbacks."""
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


def build_species_heatmap(species: str, lat: float, lon: float, wind_mph: float) -> list[list[float]]:
    """Builds [lat, lon, weight] heat map points around the active area for a given fish species."""
    # Offset cluster coordinates relative to the active map center so it tracks where you fish
    d_lat = lat - HARBOR_LAT
    d_lon = lon - HARBOR_LON
    wind_boost = 1.25 if wind_mph >= 15.0 else 1.0

    if species == "Redfish":
        raw_points = [
            (28.680, -95.985, 0.95 * wind_boost),
            (28.672, -95.974, 0.80 * wind_boost),
            (28.636, -95.979, 0.75 * wind_boost),
            (28.617, -95.964, 0.65),
        ]
    elif species == "Speckled Trout":
        raw_points = [
            (28.655, -95.942, 0.95),
            (28.664, -95.955, 0.85),
            (28.642, -95.950, 0.70),
            (28.622, -95.958, 0.60),
        ]
    else:  # Flounder
        raw_points = [
            (28.616, -95.966, 0.95),
            (28.649, -95.945, 0.75),
            (28.668, -95.968, 0.65),
            (28.630, -95.972, 0.60),
        ]

    return [[p_lat + d_lat, p_lon + d_lon, min(1.0, p_weight)] for p_lat, p_lon, p_weight in raw_points]


def evaluate_spot_for_conditions(
    spot: dict,
    center_lat: float,
    center_lon: float,
    wind_mph: float,
    tide_state: str,
) -> tuple[bool, str, float]:
    """Determines if a candidate spot fits current conditions and returns (is_good, reason, nm)."""
    dist_nm = calculate_nautical_miles(center_lat, center_lon, spot["lat"], spot["lon"])
    min_w, max_w = spot["wind_range"]
    habitat = spot["habitat"]

    if wind_mph >= 16.0 and habitat in ("leeward_flat", "back_bay_flat"):
        return True, f"High wind ({wind_mph:.1f} mph): sheltered water. {spot['note']}", dist_nm

    if tide_state in ("Incoming", "Outgoing") and habitat == "current_cut":
        return True, f"{tide_state} tide: active water flow. {spot['note']}", dist_nm

    if min_w <= wind_mph <= max_w:
        return True, f"Fits wind ({wind_mph:.1f} mph). {spot['note']}", dist_nm

    return False, f"Secondary for {wind_mph:.1f} mph / {tide_state} tide. {spot['note']}", dist_nm


def build_map(
    lat: float,
    lon: float,
    zoom: int,
    species: str,
    wind_mph: float,
    tide_state: str,
    show_heatmap: bool,
    show_markers: bool,
) -> folium.Map:
    """Creates the Folium map centered on the user's current fishing area."""
    fishing_map = folium.Map(
        location=[lat, lon],
        zoom_start=zoom,
        tiles="OpenStreetMap",
        control_scale=True,
    )

    # Active fishing position marker
    folium.Marker(
        location=[lat, lon],
        tooltip="Current Fishing Location",
        popup=folium.Popup(
            f"<b>Current Location</b><br>Lat: {lat:.4f}, Lon: {lon:.4f}<br>Wind: {wind_mph:.1f} mph",
            max_width=220,
        ),
        icon=folium.Icon(color="blue", icon="anchor", prefix="fa"),
    ).add_to(fishing_map)

    if show_heatmap:
        heat_data = build_species_heatmap(species, lat, lon, wind_mph)
        HeatMap(
            heat_data,
            name=f"{species} Heat Map",
            radius=30,
            blur=22,
            min_opacity=0.35,
            max_zoom=14,
        ).add_to(fishing_map)

    if show_markers:
        for spot in SPOT_CANDIDATES:
            is_good, reason, dist_nm = evaluate_spot_for_conditions(
                spot, lat, lon, wind_mph, tide_state
            )
            marker_color = "#16a34a" if is_good else "#64748b"
            radius_px = 10 if is_good else 7
            status_label = "Strong Condition Match" if is_good else "Condition Secondary"

            popup_html = (
                f"<div style='font-family:sans-serif;font-size:13px;'>"
                f"<strong>{status_label}</strong><br>"
                f"Distance: {dist_nm} NM<br>"
                f"<span>{reason}</span>"
                f"</div>"
            )
            folium.CircleMarker(
                location=[spot["lat"], spot["lon"]],
                radius=radius_px,
                color=marker_color,
                weight=2,
                fill=True,
                fill_color=marker_color,
                fill_opacity=0.85,
                tooltip=f"{status_label} ({dist_nm} NM)",
                popup=folium.Popup(popup_html, max_width=260),
            ).add_to(fishing_map)

    folium.LayerControl(collapsed=False).add_to(fishing_map)
    return fishing_map


def main() -> None:
    st.title("Matagorda Bay Tactical Fishing Map")

    # Controls for location, species heat map, and fishing conditions
    col1, col2, col3, col4 = st.columns([1.2, 1.2, 1.0, 1.0])
    with col1:
        lat = st.number_input("Latitude", value=HARBOR_LAT, format="%.4f", step=0.0050)
    with col2:
        lon = st.number_input("Longitude", value=HARBOR_LON, format="%.4f", step=0.0050)
    with col3:
        species = st.selectbox(
            "Fish Heat Map",
            options=["Redfish", "Speckled Trout", "Flounder"],
            index=0,
        )
    with col4:
        tide_state = st.selectbox(
            "Tide Movement",
            options=["Incoming", "Outgoing", "Slack"],
            index=0,
        )

    fetched = fetch_current_conditions(lat, lon)

    c1, c2, c3, c4 = st.columns([1.2, 1.0, 1.0, 1.0])
    with c1:
        wind_mph = st.slider(
            "Wind Speed (mph)",
            min_value=0.0,
            max_value=35.0,
            value=min(35.0, max(0.0, round(fetched["windspeed"], 1))),
            step=0.5,
        )
    with c2:
        zoom = st.slider("Map Zoom", min_value=9, max_value=14, value=11)
    with c3:
        show_heatmap = st.checkbox("Show Heat Map", value=True)
    with c4:
        show_markers = st.checkbox("Show Condition Markers", value=True)

    st.caption(
        f"Air Temp: {fetched['temperature']:.1f}°F | "
        f"Wind Dir: {fetched['winddirection']:.0f}° | "
        f"Green markers = suited to current wind & tide; Gray markers = secondary."
    )

    fishing_map = build_map(
        lat=lat,
        lon=lon,
        zoom=zoom,
        species=species,
        wind_mph=wind_mph,
        tide_state=tide_state,
        show_heatmap=show_heatmap,
        show_markers=show_markers,
    )

    st_folium(fishing_map, width="100%", height=560, returned_objects=[])


if __name__ == "__main__":
    main()
