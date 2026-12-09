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
        for p_lat, p_lon, p_weight in raw_points
    ]


def build_condition_fish_points(
    lat: float,
    lon: float,
    wind_mph: float,
    wind_dir: float,
    tide_state: str,
) -> list[dict]:
    d_lat = lat - HARBOR_LAT
    d_lon = lon - HARBOR_LON

    rad = math.radians(wind_dir)
    shift_scale = min(0.015, wind_mph * 0.0006)
    wind_d_lat = math.cos(rad) * shift_scale
    wind_d_lon = math.sin(rad) * shift_scale

    base_clusters = [
        {
            "lat": 28.6775 + d_lat + wind_d_lat,
            "lon": -95.9830 + d_lon + wind_d_lon,
            "fish_group": "Redfish / Sheltered Flat",
            "score": 92 if wind_mph >= 14.0 else 76,
            "reason": "Leeward flat profile; holds fish when chop builds.",
        },
        {
            "lat": 28.6535 + d_lat,
            "lon": -95.9405 + d_lon,
            "fish_group": "Speckled Trout / Channel Edge",
            "score": 90 if wind_mph <= 18.0 else 65,
            "reason": "Depth transition along channel edge; favors clean/moderate wind.",
        },
        {
            "lat": 28.6165 + d_lat,
            "lon": -95.9648 + d_lon,
            "fish_group": "Flounder & Redfish / Current Cut",
            "score": 94 if tide_state in ("Incoming", "Outgoing") else 62,
            "reason": "Moving water funnels bait through constriction.",
        },
        {
            "lat": 28.6238 + d_lat,
            "lon": -95.9518 + d_lon,
            "fish_group": "Redfish & Flounder / Drain",
            "score": 91 if tide_state == "Outgoing" else 68,
            "reason": "Draining margin; strong when falling tide pulls bait out.",
        },
        {
            "lat": 28.6638 + d_lat,
            "lon": -95.9558 + d_lon,
            "fish_group": "Speckled Trout / Shell Drift",
            "score": 86 if 5.0 <= wind_mph <= 19.0 else 67,
            "reason": "Shell/drift contour; active in steady drift conditions.",
        },
        {
            "lat": 28.6348 + d_lat + wind_d_lat,
            "lon": -95.9778 + d_lon + wind_d_lon,
            "fish_group": "Redfish / Back-Bay Flat",
            "score": 88 if wind_mph >= 12.0 or tide_state == "Incoming" else 70,
            "reason": "Protected inner flat; pushes/holds fish on rising water or breeze.",
        },
    ]

    for pt in base_clusters:
        pt["dist_nm"] = calculate_nautical_miles(lat, lon, pt["lat"], pt["lon"])

    return sorted(base_clusters, key=lambda x: x["score"], reverse=True)


def evaluate_spot_for_conditions(
    spot: dict,
    center_lat: float,
    center_lon: float,
    wind_mph: float,
    tide_state: str,
) -> tuple[bool, str, float]:
    dist_nm = calculate_nautical_miles(center_lat, center_lon, spot["lat"], spot["lon"])
    min_w, max_w = spot["wind_range"]
    habitat = spot["habitat"]
    tide_ok = tide_state in spot["tides"]

    if wind_mph >= 16.0 and habitat in ("leeward_flat", "back_bay_flat") and tide_ok:
        return True, f"High wind ({wind_mph:.1f} mph) & {tide_state} tide: sheltered water. {spot['note']}", dist_nm

    if tide_state in ("Incoming", "Outgoing") and habitat in ("current_cut", "marsh_drain") and tide_ok:
        return True, f"{tide_state} tide: active water flow. {spot['note']}", dist_nm

    if min_w <= wind_mph <= max_w and tide_ok:
        return True, f"Fits {wind_mph:.1f} mph wind & {tide_state} tide. {spot['note']}", dist_nm

    return False, f"Secondary for {wind_mph:.1f} mph / {tide_state} tide. {spot['note']}", dist_nm


def build_map(
    lat: float,
    lon: float,
    zoom: int,
    selected_heatmaps: list[str],
    wind_mph: float,
    wind_dir: float,
    tide_state: str,
    show_markers: bool,
    show_condition_points: bool,
    loc_source: str,
) -> tuple[folium.Map, list[dict]]:
    fishing_map = folium.Map(
        location=[lat, lon],
        zoom_start=zoom,
        tiles="OpenStreetMap",
        control_scale=True,
    )

    folium.Marker(
        location=[lat, lon],
        tooltip=f"Current Location ({loc_source})",
        popup=folium.Popup(
            f"<b>Current Location ({loc_source})</b><br>Lat: {lat:.4f}, Lon: {lon:.4f}<br>Wind: {wind_mph:.1f} mph @ {wind_dir:.0f}°",
            max_width=240,
        ),
        icon=folium.Icon(color="blue", icon="anchor", prefix="fa"),
    ).add_to(fishing_map)

    gradients = {
        "Redfish": {0.2: "blue", 0.5: "lime", 0.8: "orange", 1.0: "red"},
        "Speckled Trout": {0.2: "cyan", 0.5: "teal", 0.8: "yellow", 1.0: "magenta"},
        "Flounder": {0.2: "lightblue", 0.5: "green", 0.8: "gold", 1.0: "darkred"},
        "Bait & Current Zones": {0.2: "purple", 0.5: "blue", 0.8: "cyan", 1.0: "yellow"},
        "General Fish Activity": {0.2: "navy", 0.5: "green", 0.8: "orange", 1.0: "red"},
    }

    for sp in selected_heatmaps:
        heat_data = build_species_heatmap(sp, lat, lon, wind_mph, tide_state)
        HeatMap(
            heat_data,
            name=f"{sp} Heat Map",
            radius=30,
            blur=22,
            min_opacity=0.35,
            max_zoom=14,
            gradient=gradients.get(sp),
        ).add_to(fishing_map)

    condition_points = build_condition_fish_points(lat, lon, wind_mph, wind_dir, tide_state)
    if show_condition_points:
        for idx, pt in enumerate(condition_points, start=1):
            pt_color = "#dc2626" if pt["score"] >= 85 else "#d97706"
            popup_html = (
                f"<div style='font-family:sans-serif;font-size:13px;'>"
                f"<strong>#{idx} {pt['fish_group']}</strong><br>"
                f"Condition Score: {pt['score']}/100 | Dist: {pt['dist_nm']} NM<br>"
                f"Coords: {pt['lat']:.4f}, {pt['lon']:.4f}<br>"
                f"<span>{pt['reason']}</span>"
                f"</div>"
            )
            folium.CircleMarker(
                location=[pt["lat"], pt["lon"]],
                radius=7,
                color=pt_color,
                weight=2,
                fill=True,
                fill_color=pt_color,
                fill_opacity=0.75,
                tooltip=f"Score {pt['score']} | {pt['lat']:.4f}, {pt['lon']:.4f}",
                popup=folium.Popup(popup_html, max_width=270),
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
                f"Coords: {spot['lat']:.4f}, {spot['lon']:.4f}<br>"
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
                fill_opacity=0.88,
                tooltip=f"{status_label} ({dist_nm} NM)",
                popup=folium.Popup(popup_html, max_width=270),
            ).add_to(fishing_map)

    folium.LayerControl(collapsed=False).add_to(fishing_map)
    return fishing_map, condition_points


def main() -> None:
    st.title("Matagorda Bay Tactical Fishing Map")

    with st.sidebar:
        st.header("Map & Condition Controls")
        use_device_gps = st.checkbox("Use Device GPS Location", value=True)

        gps_lat = None
        gps_lon = None
        loc_source = "Harbor Default"

        if use_device_gps:
            geo = get_geolocation()
            if geo and "coords" in geo:
                gps_lat = float(geo["coords"]["latitude"])
                gps_lon = float(geo["coords"]["longitude"])
                loc_source = "Device GPS"

        lat = st.number_input(
            "Latitude",
            value=gps_lat if gps_lat is not None else HARBOR_LAT,
            format="%.4f",
            step=0.0050,
        )
        lon = st.number_input(
            "Longitude",
            value=gps_lon if gps_lon is not None else HARBOR_LON,
            format="%.4f",
            step=0.0050,
        )

        selected_heatmaps = st.multiselect(
            "Fish & Zone Heat Maps",
            options=[
                "Redfish",
                "Speckled Trout",
                "Flounder",
                "Bait & Current Zones",
                "General Fish Activity",
            ],
            default=["Redfish", "Speckled Trout", "Bait & Current Zones"],
        )

        tide_state = st.selectbox(
            "Tide Movement",
            options=["Incoming", "Outgoing", "Slack"],
            index=0,
        )

        fetched = fetch_current_conditions(lat, lon)

        wind_mph = st.slider(
            "Wind Speed (mph)",
            min_value=0.0,
            max_value=35.0,
            value=min(35.0, max(0.0, round(fetched["windspeed"], 1))),
            step=0.5,
        )
        wind_dir = st.slider(
            "Wind Direction (deg)",
            min_value=0.0,
            max_value=360.0,
            value=min(360.0, max(0.0, round(fetched["winddirection"], 0))),
            step=5.0,
        )
        zoom = st.slider("Map Zoom", min_value=9, max_value=14, value=11)
        show_condition_points = st.checkbox("Show Condition Fish Coordinates", value=True)
        show_markers = st.checkbox("Show General Condition Markers", value=True)

    st.caption(
        f"Location Source: {loc_source} ({lat:.4f}, {lon:.4f}) | "
        f"Air Temp: {fetched['temperature']:.1f}°F | "
        f"Wind: {wind_mph:.1f} mph @ {wind_dir:.0f}° | Tide: {tide_state}"
    )

    fishing_map, condition_points = build_map(
        lat=lat,
        lon=lon,
        zoom=zoom,
        selected_heatmaps=selected_heatmaps,
        wind_mph=wind_mph,
        wind_dir=wind_dir,
        tide_state=tide_state,
        show_markers=show_markers,
        show_condition_points=show_condition_points,
        loc_source=loc_source,
    )

    st_folium(fishing_map, width="100%", height=560, returned_objects=[])

    if show_condition_points and condition_points:
        with st.expander("Condition-Driven Fish Coordinates (Lat / Lon)"):
            for idx, pt in enumerate(condition_points, start=1):
                st.write(
                    f"**#{idx} — {pt['fish_group']}** | Score: **{pt['score']}/100** | "
                    f"Coords: `{pt['lat']:.4f}, {pt['lon']:.4f}` ({pt['dist_nm']} NM) — {pt['reason']}"
                )


if __name__ == "__main__":
    main()
