import math
import random
import folium
from folium.plugins import HeatMap
import streamlit as st
from streamlit_folium import st_folium

st.set_page_config(page_title="Tactical Fishing Map", layout="wide")

DEFAULT_LAT = 28.6943
DEFAULT_LON = -95.9681


def km_to_deg_lat(km: float) -> float:
    return km / 111.32


def km_to_deg_lon(km: float, lat: float) -> float:
    cos_lat = max(math.cos(math.radians(lat)), 0.1)
    return km / (111.32 * cos_lat)


def generate_cluster_points(
    center_lat: float,
    center_lon: float,
    radius_nm: float,
    seed: int,
    count: int = 45,
    angle_offset_deg: float = 0.0,
    radial_min: float = 0.15,
    radial_max: float = 0.92,
) -> list[list[float]]:
    rng = random.Random(seed)
    radius_km = radius_nm * 1.852
    points: list[list[float]] = []

    for _ in range(count):
        r_frac = rng.uniform(radial_min, radial_max)
        dist_km = radius_km * math.sqrt(r_frac)
        theta = math.radians(rng.uniform(-55.0, 55.0) + angle_offset_deg)
        d_north = dist_km * math.cos(theta)
        d_east = dist_km * math.sin(theta)
        lat = center_lat + km_to_deg_lat(d_north)
        lon = center_lon + km_to_deg_lon(d_east, center_lat)
        weight = round(rng.uniform(0.45, 1.0), 2)
        points.append([lat, lon, weight])

    return points


def build_spots(
    center_lat: float,
    center_lon: float,
    radius_nm: float,
    fish_type: str,
    flow: str,
    wind_speed: float,
    wind_dir: float,
) -> list[dict]:
    radius_km = radius_nm * 1.852
    spot_defs = [
        (
            "Channel / Depth Breakline",
            94 if "Trout" in fish_type else 82,
            0.55 * radius_km,
            wind_dir + 90.0,
            "Depth transition along channel or drop-off where fish stage.",
        ),
        (
            "Pass / Cut / Moving-Water Funnel",
            90 if "Incoming" in flow or "Outgoing" in flow else 74,
            0.70 * radius_km,
            wind_dir + 180.0,
            "Moving water funnels bait; active during tide or current shifts.",
        ),
        (
            "Leeward / Wind-Protected Flat or Shoreline",
            88 if wind_speed >= 12.0 else 72,
            0.60 * radius_km,
            wind_dir + 180.0,
            "Sheltered from wind chop; holds fish when bay winds build.",
        ),
        (
            "Windward / Bait Push Edge",
            85 if "Redfish" in fish_type or wind_speed >= 8.0 else 73,
            0.65 * radius_km,
            wind_dir,
            "Wind pushes bait along grass edges, shell, and shorelines.",
        ),
        (
            "Shell / Grass / Cover Margin",
            80,
            0.45 * radius_km,
            wind_dir - 75.0,
            "Shallow structure and margin feeding zone around the scan area.",
        ),
    ]

    results = []
    for idx, (name, base_score, dist_km, bearing_deg, desc) in enumerate(spot_defs, start=1):
        rad = math.radians(bearing_deg)
        d_north = dist_km * math.cos(rad)
        d_east = dist_km * math.sin(rad)
        lat = round(center_lat + km_to_deg_lat(d_north), 4)
        lon = round(center_lon + km_to_deg_lon(d_east, center_lat), 4)
        dist_nm = round(dist_km / 1.852, 2)
        score = max(50, min(99, int(base_score)))
        results.append(
            {
                "rank": idx,
                "name": name,
                "score": score,
                "lat": lat,
                "lon": lon,
                "dist_nm": dist_nm,
                "desc": desc,
            }
        )
    return results


if "lat" not in st.session_state:
    st.session_state.lat = DEFAULT_LAT
if "lon" not in st.session_state:
    st.session_state.lon = DEFAULT_LON
if "last_gps_mode" not in st.session_state:
    st.session_state.last_gps_mode = False

st.sidebar.header("Area & Condition Controls")
use_gps = st.sidebar.checkbox("Use Device GPS Location", value=st.session_state.last_gps_mode)

if use_gps and not st.session_state.last_gps_mode:
    st.sidebar.info("Browser GPS is not directly exposed in standard Streamlit server state; keep manual coordinates or set your current coordinates below.")

st.session_state.last_gps_mode = use_gps

lat = st.sidebar.number_input(
    "Latitude",
    min_value=-90.0,
    max_value=90.0,
    value=float(st.session_state.lat),
    step=0.01,
    format="%.4f",
)
lon = st.sidebar.number_input(
    "Longitude",
    min_value=-180.0,
    max_value=180.0,
    value=float(st.session_state.lon),
    step=0.01,
    format="%.4f",
)

st.session_state.lat = lat
st.session_state.lon = lon

radius_nm = st.sidebar.slider("Scan Radius (NM)", min_value=0.5, max_value=20.0, value=6.0, step=0.5)
fish_type = st.sidebar.selectbox(
    "Target Fish Type",
    ["Trout / Pelagic & Reef", "Redfish / Inshore"],
)

all_layers = [
    "Redfish / Inshore Heat Map",
    "Trout / Pelagic & Reef Heat Map",
    "Bait & Current Zones Heat Map",
    "General Fish Activity Heat Map",
]
default_layers = [
    "Redfish / Inshore Heat Map",
    "Trout / Pelagic & Reef Heat Map",
]
selected_layers = st.sidebar.multiselect("Heat Map Layers", all_layers, default=default_layers)

flow = st.sidebar.selectbox(
    "Water / Tide Movement",
    ["Incoming / Rising", "Outgoing / Falling", "Slack / High", "Slack / Low"],
)
wind_speed = st.sidebar.slider("Wind Speed (mph)", min_value=0.0, max_value=35.0, value=11.5, step=0.5)
wind_dir = st.sidebar.slider("Wind Direction (deg)", min_value=0.0, max_value=360.0, value=346.0, step=1.0)
zoom_level = st.sidebar.slider("Map Zoom", min_value=7, max_value=15, value=11, step=1)
show_coords_list = st.sidebar.checkbox("Show Condition Fish Coordinates", value=True)
show_markers = st.sidebar.checkbox("Show Condition Spot Markers", value=True)

st.title("Tactical Fishing Map")
st.caption(
    f"Active Center: ({lat:.4f}, {lon:.4f}) | Radius: {radius_nm:.2f} NM | "
    f"Target: {fish_type} | Wind: {wind_speed:.1f} mph @ {wind_dir:.0f}° | Flow: {flow}"
)

spots = build_spots(lat, lon, radius_nm, fish_type, flow, wind_speed, wind_dir)
top_spot = spots[0]
st.info(
    f"Top Zone — {top_spot['name']} at {top_spot['lat']:.4f}, {top_spot['lon']:.4f} "
    f"({top_spot['dist_nm']} NM) | Score: {top_spot['score']}/100"
)

fmap = folium.Map(location=[lat, lon], zoom_start=zoom_level, tiles="OpenStreetMap")

seed_base = int(abs(lat * 10000) + abs(lon * 10000) + radius_nm * 100)

layer_configs = {
    "Redfish / Inshore Heat Map": {
        "angle": -110.0,
        "seed_offset": 11,
        "gradient": {0.2: "#fee5d9", 0.5: "#fb6a4a", 0.8: "#de2d26", 1.0: "#a50f15"},
    },
    "Trout / Pelagic & Reef Heat Map": {
        "angle": 70.0,
        "seed_offset": 29,
        "gradient": {0.2: "#deebf7", 0.5: "#4292c6", 0.8: "#08519c", 1.0: "#08306b"},
    },
    "Bait & Current Zones Heat Map": {
        "angle": 0.0,
        "seed_offset": 47,
        "gradient": {0.2: "#edf8e9", 0.5: "#74c476", 0.8: "#238b45", 1.0: "#005a32"},
    },
    "General Fish Activity Heat Map": {
        "angle": 165.0,
        "seed_offset": 73,
        "gradient": {0.2: "#fff7bc", 0.5: "#fec44f", 0.8: "#ec7014", 1.0: "#993404"},
    },
}

for layer_name in all_layers:
    cfg = layer_configs[layer_name]
    pts = generate_cluster_points(
        center_lat=lat,
        center_lon=lon,
        radius_nm=radius_nm,
        seed=seed_base + cfg["seed_offset"],
        count=50,
        angle_offset_deg=cfg["angle"],
        radial_min=0.15,
        radial_max=0.95,
    )
    fg = folium.FeatureGroup(name=layer_name, show=(layer_name in selected_layers))
    HeatMap(
        pts,
        radius=26,
        blur=18,
        min_opacity=0.35,
        gradient=cfg["gradient"],
    ).add_to(fg)
    fg.add_to(fmap)

if show_markers:
    marker_group = folium.FeatureGroup(name="Condition Spot Markers", show=True)
    for spot in spots:
        folium.CircleMarker(
            location=[spot["lat"], spot["lon"]],
            radius=8,
            color="#111111",
            weight=2,
            fill=True,
            fill_color="#ffdd00",
            fill_opacity=0.9,
            popup=f"#{spot['rank']} {spot['name']} ({spot['score']}/100) — {spot['lat']}, {spot['lon']}",
            tooltip=f"#{spot['rank']} {spot['name']} ({spot['score']}/100)",
        ).add_to(marker_group)
    marker_group.add_to(fmap)

folium.LayerControl(collapsed=False).add_to(fmap)

st_folium(fmap, width=None, height=540, returned_objects=[])

if show_coords_list:
    with st.expander("Condition-Driven Fish Coordinates (Lat / Lon)", expanded=True):
        for spot in spots:
            st.markdown(
                f"**#{spot['rank']} — {spot['name']}** | Score: *{spot['score']}/100* | "
                f"Coords: `{spot['lat']:.4f}, {spot['lon']:.4f}` ({spot['dist_nm']} NM) — {spot['desc']}"
            )
