import math
import random
import urllib.parse
import urllib.request
import json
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


def normalize_deg(deg: float) -> float:
    return deg % 360.0


def compute_movement_vector(
    fish_type: str,
    flow: str,
    wind_speed: float,
    wind_dir: float,
) -> tuple[float, float]:
    wind_rad = math.radians(wind_dir)
    wx = math.sin(wind_rad) * (wind_speed / 20.0)
    wy = math.cos(wind_rad) * (wind_speed / 20.0)

    if "Incoming" in flow:
        fx, fy = 0.25, 0.55
    elif "Outgoing" in flow:
        fx, fy = -0.25, -0.55
    elif "High" in flow:
        fx, fy = 0.10, 0.15
    else:
        fx, fy = -0.10, -0.15

    if "Redfish" in fish_type:
        vx = 0.65 * wx + 0.35 * fx
        vy = 0.65 * wy + 0.35 * fy
    else:
        vx = 0.35 * wx + 0.65 * fx
        vy = 0.35 * wy + 0.65 * fy

    mag = math.hypot(vx, vy)
    heading_deg = normalize_deg(math.degrees(math.atan2(vx, vy))) if mag > 1e-4 else normalize_deg(wind_dir)
    strength = min(1.0, max(0.15, mag))
    return heading_deg, strength


@st.cache_data(ttl=900, show_spinner=False)
def fetch_water_features(lat: float, lon: float, radius_nm: float) -> list[tuple[float, float]]:
    radius_m = int(min(radius_nm * 1852.0, 25000.0))
    query = f"""
    [out:json][timeout:8];
    (
      way["natural"="water"](around:{radius_m},{lat},{lon});
      relation["natural"="water"](around:{radius_m},{lat},{lon});
      way["waterway"~"river|canal|stream|tidal_channel"](around:{radius_m},{lat},{lon});
      way["natural"="bay"](around:{radius_m},{lat},{lon});
    );
    out center 120;
    """
    url = "https://overpass-api.de/api/interpreter"
    data = urllib.parse.urlencode({"data": query}).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "TacticalFishingMap/1.0"})
    coords: list[tuple[float, float]] = []
    try:
        with urllib.request.urlopen(req, timeout=6) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            for el in payload.get("elements", []):
                if "lat" in el and "lon" in el:
                    coords.append((float(el["lat"]), float(el["lon"])))
                elif "center" in el and "lat" in el["center"] and "lon" in el["center"]:
                    coords.append((float(el["center"]["lat"]), float(el["center"]["lon"])))
    except Exception:
        return []
    return coords


def snap_to_water_if_available(
    lat: float,
    lon: float,
    water_points: list[tuple[float, float]],
    rng: random.Random,
    max_snap_km: float = 1.2,
) -> tuple[float, float, bool]:
    if not water_points:
        return lat, lon, False

    best_pt = None
    best_dist = float("inf")
    for wlat, wlon in water_points:
        d_km = math.hypot((lat - wlat) * 111.32, (lon - wlon) * 111.32 * max(math.cos(math.radians(lat)), 0.1))
        if d_km < best_dist:
            best_dist = d_km
            best_pt = (wlat, wlon)

    if best_pt and best_dist <= max_snap_km:
        jitter_km = rng.uniform(0.02, 0.22)
        ang = rng.uniform(0.0, 2.0 * math.pi)
        nlat = best_pt[0] + km_to_deg_lat(jitter_km * math.cos(ang))
        nlon = best_pt[1] + km_to_deg_lon(jitter_km * math.sin(ang), best_pt[0])
        return nlat, nlon, True

    anchor = rng.choice(water_points)
    jitter_km = rng.uniform(0.03, 0.35)
    ang = rng.uniform(0.0, 2.0 * math.pi)
    nlat = anchor[0] + km_to_deg_lat(jitter_km * math.cos(ang))
    nlon = anchor[1] + km_to_deg_lon(jitter_km * math.sin(ang), anchor[0])
    return nlat, nlon, True


def generate_behavior_points(
    center_lat: float,
    center_lon: float,
    radius_nm: float,
    heading_deg: float,
    strength: float,
    layer_kind: str,
    seed: int,
    water_points: list[tuple[float, float]],
    count: int = 55,
) -> list[list[float]]:
    rng = random.Random(seed)
    radius_km = radius_nm * 1.852
    points: list[list[float]] = []

    if layer_kind == "bait":
        dir_offset = 0.0
        radial_bias = 0.65
    elif layer_kind == "redfish":
        dir_offset = 18.0
        radial_bias = 0.55
    elif layer_kind == "trout":
        dir_offset = -22.0
        radial_bias = 0.72
    else:
        dir_offset = 45.0
        radial_bias = 0.60

    target_bearing = normalize_deg(heading_deg + dir_offset)

    for _ in range(count):
        spread = rng.gauss(0.0, 38.0 * (1.25 - 0.35 * strength))
        bearing_rad = math.radians(normalize_deg(target_bearing + spread))
        dist_km = radius_km * min(0.95, max(0.08, rng.betavariate(2.0, 1.8) * (0.7 + 0.3 * radial_bias)))

        raw_lat = center_lat + km_to_deg_lat(dist_km * math.cos(bearing_rad))
        raw_lon = center_lon + km_to_deg_lon(dist_km * math.sin(bearing_rad), center_lat)

        plat, plon, snapped = snap_to_water_if_available(raw_lat, raw_lon, water_points, rng)
        align = max(0.2, math.cos(math.radians(spread)))
        weight = round(min(1.0, (0.35 + 0.55 * align + 0.15 * strength) * rng.uniform(0.75, 1.1)), 2)
        if snapped:
            weight = round(min(1.0, weight * 1.05), 2)
        points.append([plat, plon, weight])

    return points


def build_spots(
    center_lat: float,
    center_lon: float,
    radius_nm: float,
    fish_type: str,
    flow: str,
    wind_speed: float,
    wind_dir: float,
    heading_deg: float,
    water_points: list[tuple[float, float]],
) -> list[dict]:
    rng = random.Random(int(abs(center_lat * 10000) + abs(center_lon * 10000) + wind_speed * 10 + wind_dir))
    radius_km = radius_nm * 1.852
    leeward_deg = normalize_deg(wind_dir + 180.0)
    windward_deg = normalize_deg(wind_dir)

    spot_specs = [
        (
            "Predicted Heading / Staging Pocket",
            min(97, int(78 + wind_speed * 0.6 + (10 if "Incoming" in flow or "Outgoing" in flow else 0))),
            0.52 * radius_km,
            heading_deg,
            "Projected movement path based on current wind vector, water flow, and target species.",
        ),
        (
            "Bait Drift & Current Seam",
            min(95, int(74 + (14 if "Incoming" in flow or "Outgoing" in flow else 4) + wind_speed * 0.4)),
            0.62 * radius_km,
            normalize_deg(heading_deg + 25.0),
            "Moving water and drift line concentrating forage and predatory strikes.",
        ),
        (
            "Windward Bait Accumulation Edge",
            min(93, int(68 + wind_speed * 1.2 + (8 if "Redfish" in fish_type else 3))),
            0.68 * radius_km,
            windward_deg,
            "Downwind/windward edge where surface push stacks bait along structure.",
        ),
        (
            "Leeward Wind-Sheltered Pocket",
            min(92, int(66 + wind_speed * 1.3 + (7 if "Trout" in fish_type else 5))),
            0.48 * radius_km,
            leeward_deg,
            "Protected water out of heavy chop where fish hold when winds build.",
        ),
        (
            "Transition / Structure Margin",
            84,
            0.40 * radius_km,
            normalize_deg(heading_deg - 65.0),
            "Depth, grass, or channel edge connecting resting and feeding water.",
        ),
    ]

    results = []
    for idx, (name, score, dist_km, bearing_deg, desc) in enumerate(spot_specs, start=1):
        rad = math.radians(bearing_deg)
        raw_lat = center_lat + km_to_deg_lat(dist_km * math.cos(rad))
        raw_lon = center_lon + km_to_deg_lon(dist_km * math.sin(rad), center_lat)
        plat, plon, _ = snap_to_water_if_available(raw_lat, raw_lon, water_points, rng, max_snap_km=1.8)
        actual_km = math.hypot((plat - center_lat) * 111.32, (plon - center_lon) * 111.32 * max(math.cos(math.radians(center_lat)), 0.1))
        results.append(
            {
                "rank": idx,
                "name": name,
                "score": max(55, min(99, int(score))),
                "lat": round(plat, 4),
                "lon": round(plon, 4),
                "dist_nm": round(actual_km / 1.852, 2),
                "desc": desc,
            }
        )
    return results


if "lat" not in st.session_state:
    st.session_state.lat = DEFAULT_LAT
if "lon" not in st.session_state:
    st.session_state.lon = DEFAULT_LON
if "zoom" not in st.session_state:
    st.session_state.zoom = 11

st.sidebar.header("Area & Condition Controls")
use_gps = st.sidebar.checkbox("Use Device GPS Location", value=False)
if use_gps:
    st.sidebar.caption("Manual coordinates and map panning stay active across U.S. locations.")

lat_input = st.sidebar.number_input(
    "Latitude",
    min_value=-90.0,
    max_value=90.0,
    value=float(st.session_state.lat),
    step=0.01,
    format="%.4f",
)
lon_input = st.sidebar.number_input(
    "Longitude",
    min_value=-180.0,
    max_value=180.0,
    value=float(st.session_state.lon),
    step=0.01,
    format="%.4f",
)

if abs(lat_input - st.session_state.lat) > 1e-6 or abs(lon_input - st.session_state.lon) > 1e-6:
    st.session_state.lat = float(lat_input)
    st.session_state.lon = float(lon_input)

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
selected_layers = st.sidebar.multiselect(
    "Heat Map Layers",
    all_layers,
    default=["Redfish / Inshore Heat Map", "Trout / Pelagic & Reef Heat Map", "Bait & Current Zones Heat Map"],
)

flow = st.sidebar.selectbox(
    "Water / Tide Movement",
    ["Incoming / Rising", "Outgoing / Falling", "Slack / High", "Slack / Low"],
)
wind_speed = st.sidebar.slider("Wind Speed (mph)", min_value=0.0, max_value=35.0, value=11.5, step=0.5)
wind_dir = st.sidebar.slider("Wind Direction (deg)", min_value=0.0, max_value=360.0, value=346.0, step=1.0)
zoom_level = st.sidebar.slider(
    "Map Zoom",
    min_value=7,
    max_value=16,
    value=int(st.session_state.zoom),
    step=1,
)
show_coords_list = st.sidebar.checkbox("Show Condition Fish Coordinates", value=True)
show_markers = st.sidebar.checkbox("Show Condition Spot Markers", value=True)

active_lat = float(st.session_state.lat)
active_lon = float(st.session_state.lon)
heading_deg, movement_strength = compute_movement_vector(fish_type, flow, wind_speed, wind_dir)
water_points = fetch_water_features(active_lat, active_lon, radius_nm)
spots = build_spots(
    active_lat,
    active_lon,
    radius_nm,
    fish_type,
    flow,
    wind_speed,
    wind_dir,
    heading_deg,
    water_points,
)

st.title("Tactical Fishing Map")
st.caption(
    f"Center: ({active_lat:.4f}, {active_lon:.4f}) | Radius: {radius_nm:.2f} NM | "
    f"Projected Heading: {heading_deg:.0f}° ({movement_strength:.0%} drift drive) | "
    f"Target: {fish_type} | Wind: {wind_speed:.1f} mph @ {wind_dir:.0f}° | Flow: {flow}"
)

top_spot = spots[0]
st.info(
    f"Top Projected Zone — {top_spot['name']} at {top_spot['lat']:.4f}, {top_spot['lon']:.4f} "
    f"({top_spot['dist_nm']} NM) | Score: {top_spot['score']}/100"
)

fmap = folium.Map(location=[active_lat, active_lon], zoom_start=zoom_level, tiles="OpenStreetMap")

seed_base = int(
    abs(active_lat * 10000)
    + abs(active_lon * 10000)
    + radius_nm * 100
    + wind_speed * 10
    + wind_dir
)

layer_specs = [
    (
        "Redfish / Inshore Heat Map",
        "redfish",
        11,
        {0.2: "#fee5d9", 0.5: "#fb6a4a", 0.8: "#de2d26", 1.0: "#a50f15"},
    ),
    (
        "Trout / Pelagic & Reef Heat Map",
        "trout",
        29,
        {0.2: "#deebf7", 0.5: "#4292c6", 0.8: "#08519c", 1.0: "#08306b"},
    ),
    (
        "Bait & Current Zones Heat Map",
        "bait",
        47,
        {0.2: "#edf8e9", 0.5: "#74c476", 0.8: "#238b45", 1.0: "#005a32"},
    ),
    (
        "General Fish Activity Heat Map",
        "general",
        73,
        {0.2: "#fff7bc", 0.5: "#fec44f", 0.8: "#ec7014", 1.0: "#993404"},
    ),
]

for layer_name, kind, offset, gradient in layer_specs:
    pts = generate_behavior_points(
        center_lat=active_lat,
        center_lon=active_lon,
        radius_nm=radius_nm,
        heading_deg=heading_deg,
        strength=movement_strength,
        layer_kind=kind,
        seed=seed_base + offset,
        water_points=water_points,
        count=55,
    )
    fg = folium.FeatureGroup(name=layer_name, show=(layer_name in selected_layers))
    HeatMap(pts, radius=24, blur=16, min_opacity=0.35, gradient=gradient).add_to(fg)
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
            fill_opacity=0.92,
            popup=f"#{spot['rank']} {spot['name']} ({spot['score']}/100) — {spot['lat']}, {spot['lon']}",
            tooltip=f"#{spot['rank']} {spot['name']} ({spot['score']}/100)",
        ).add_to(marker_group)
    marker_group.add_to(fmap)

folium.LayerControl(collapsed=False).add_to(fmap)

map_state = st_folium(fmap, width=None, height=540, returned_objects=["last_center", "zoom"])

if isinstance(map_state, dict) and map_state.get("last_center"):
    new_lat = float(map_state["last_center"]["lat"])
    new_lon = float(map_state["last_center"]["lng"])
    new_zoom = int(map_state.get("zoom") or zoom_level)
    moved_lat = abs(new_lat - active_lat) > 0.0025
    moved_lon = abs(new_lon - active_lon) > 0.0025
    zoomed = new_zoom != st.session_state.zoom
    if moved_lat or moved_lon or zoomed:
        st.session_state.lat = round(new_lat, 4)
        st.session_state.lon = round(new_lon, 4)
        st.session_state.zoom = new_zoom
        st.rerun()

if show_coords_list:
    with st.expander("Condition-Driven Fish Coordinates (Lat / Lon)", expanded=True):
        for spot in spots:
            st.markdown(
                f"**#{spot['rank']} — {spot['name']}** | Score: *{spot['score']}/100* | "
                f"Coords: `{spot['lat']:.4f}, {spot['lon']:.4f}` ({spot['dist_nm']} NM) — {spot['desc']}"
            )
