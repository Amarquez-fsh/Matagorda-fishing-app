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
MAX_COASTAL_RANGE_NM = 60.0

SPOT_CANDIDATES = [
    {
        "lat": 28.6780,
        "lon": -95.9840,
        "habitat": "leeward_flat",
        "species_presence": {"Redfish": 0.90, "Speckled Trout": 0.45, "Flounder": 0.55},
        "wind_range": (12.0, 35.0),
        "tides": ["Incoming", "Outgoing", "Slack"],
        "note": "Protected flat/grass edge; holds calmer water when wind picks up.",
    },
    {
        "lat": 28.6540,
        "lon": -95.9410,
        "habitat": "deep_edge",
        "species_presence": {"Redfish": 0.50, "Speckled Trout": 0.92, "Flounder": 0.60},
        "wind_range": (0.0, 18.0),
        "tides": ["Incoming", "Outgoing", "Slack"],
        "note": "Deeper channel transition; best when wind is light-to-moderate.",
    },
    {
        "lat": 28.6160,
        "lon": -95.9650,
        "habitat": "current_cut",
        "species_presence": {"Redfish": 0.78, "Speckled Trout": 0.65, "Flounder": 0.94},
        "wind_range": (0.0, 24.0),
        "tides": ["Incoming", "Outgoing"],
        "note": "Moving-water cut/pass; concentrates bait and predator fish.",
    },
    {
        "lat": 28.6640,
        "lon": -95.9560,
        "habitat": "shell_drift",
        "species_presence": {"Redfish": 0.55, "Speckled Trout": 0.86, "Flounder": 0.52},
        "wind_range": (4.0, 20.0),
        "tides": ["Incoming", "Outgoing"],
        "note": "Shell/drift zone; productive across moderate wind speeds.",
    },
    {
        "lat": 28.6350,
        "lon": -95.9780,
        "habitat": "back_bay_flat",
        "species_presence": {"Redfish": 0.88, "Speckled Trout": 0.40, "Flounder": 0.58},
        "wind_range": (8.0, 28.0),
        "tides": ["Incoming", "Slack"],
        "note": "Sheltered bay margin; good option when open-bay chop builds.",
    },
    {
        "lat": 28.6450,
        "lon": -95.9320,
        "habitat": "open_shell_reef",
        "species_presence": {"Redfish": 0.48, "Speckled Trout": 0.84, "Flounder": 0.45},
        "wind_range": (0.0, 15.0),
        "tides": ["Incoming", "Outgoing", "Slack"],
        "note": "Exposed shell/reef structure; strong in light wind and clean water.",
    },
    {
        "lat": 28.6240,
        "lon": -95.9520,
        "habitat": "marsh_drain",
        "species_presence": {"Redfish": 0.85, "Speckled Trout": 0.42, "Flounder": 0.82},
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


def check_fish_presence_at_location(
    lat: float,
    lon: float,
    species: str,
    wind_mph: float,
    tide_state: str,
    temp_f: float,
) -> dict:
    """Evaluates whether the selected coastal fish species is plausibly present at (lat, lon)."""
    dist_to_bay_nm = calculate_nautical_miles(lat, lon, HARBOR_LAT, HARBOR_LON)
    is_saltwater_species = species in ("Redfish", "Speckled Trout", "Flounder")

    if dist_to_bay_nm > MAX_COASTAL_RANGE_NM and is_saltwater_species:
        return {
            "present": False,
            "confidence": 0,
            "status": f"No ({species} Not Here)",
            "reason": (
                f"You are {dist_to_bay_nm} NM from Matagorda Bay (inland/outside coastal range). "
                f"{species} do not inhabit inland city/high-plains waters."
            ),
        }

    nearest_spot = min(
        SPOT_CANDIDATES,
        key=lambda s: calculate_nautical_miles(lat, lon, s["lat"], s["lon"]),
    )
    nearest_nm = calculate_nautical_miles(lat, lon, nearest_spot["lat"], nearest_spot["lon"])

    if not is_saltwater_species:
        score = int(max(35, min(95, 85 - nearest_nm * 4)))
        return {
            "present": score >= 55,
            "confidence": score,
            "status": f"Active Zone ({score}%)" if score >= 55 else f"Low Activity ({score}%)",
            "reason": f"Nearest mapped zone is {nearest_nm} NM away ({nearest_spot['habitat'].replace('_', ' ')}).",
        }

    base_prob = nearest_spot["species_presence"].get(species, 0.5)
    habitat = nearest_spot["habitat"]
    min_w, max_w = nearest_spot["wind_range"]

    # Distance decay from known bay feature
    dist_factor = max(0.25, 1.0 - (nearest_nm / 15.0))

    # Habitat & condition modifiers
    cond_mod = 1.0
    if species == "Redfish":
        if habitat in ("leeward_flat", "back_bay_flat", "marsh_drain"):
            cond_mod += 0.15
        if wind_mph >= 14.0 and habitat in ("leeward_flat", "back_bay_flat"):
            cond_mod += 0.10
    elif species == "Speckled Trout":
        if habitat in ("deep_edge", "shell_drift", "open_shell_reef"):
            cond_mod += 0.15
        if wind_mph > 22.0 and habitat == "open_shell_reef":
            cond_mod -= 0.25
        if temp_f < 52.0 or temp_f > 92.0:
            cond_mod -= 0.15
    elif species == "Flounder":
        if habitat in ("current_cut", "marsh_drain"):
            cond_mod += 0.15
        if tide_state in ("Incoming", "Outgoing"):
            cond_mod += 0.12
        else:
            cond_mod -= 0.15

    if not (min_w <= wind_mph <= max_w):
        cond_mod -= 0.12
    if tide_state not in nearest_spot["tides"]:
        cond_mod -= 0.12

    confidence = int(max(5, min(98, round(base_prob * dist_factor * cond_mod * 100))))
    present = confidence >= 55

    return {
        "present": present,
        "confidence": confidence,
        "status": f"Likely Present ({confidence}%)" if present else f"Unlikely Here ({confidence}%)",
        "reason": (
            f"Nearest bay zone ({nearest_spot['habitat'].replace('_', ' ')}) is {nearest_nm} NM away "
            f"under {wind_mph:.1f} mph wind, {temp_f:.1f}°F, and {tide_state} tide."
        ),
    }


def build_species_heatmap(
    species: str,
    bay_lat: float,
    bay_lon: float,
    wind_mph: float,
    tide_state: str,
) -> list[list[float]]:
    d_lat = bay_lat - HARBOR_LAT
    d_lon = bay_lon - HARBOR_LON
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
    bay_lat: float,
    bay_lon: float,
    target_species: str,
    wind_mph: float,
    wind_dir: float,
    tide_state: str,
) -> list[dict]:
    d_lat = bay_lat - HARBOR_LAT
    d_lon = bay_lon - HARBOR_LON

    rad = math.radians(wind_dir)
    shift_scale = min(0.015, wind_mph * 0.0006)
    wind_d_lat = math.cos(rad) * shift_scale
    wind_d_lon = math.sin(rad) * shift_scale

    base_clusters = [
        {
            "lat": 28.6775 + d_lat + wind_d_lat,
            "lon": -95.9830 + d_lon + wind_d_lon,
            "species": "Redfish",
            "fish_group": "Redfish / Sheltered Flat",
            "score": 92 if wind_mph >= 14.0 else 76,
            "reason": "Leeward flat profile; holds fish when chop builds.",
        },
        {
            "lat": 28.6535 + d_lat,
            "lon": -95.9405 + d_lon,
            "species": "Speckled Trout",
            "fish_group": "Speckled Trout / Channel Edge",
            "score": 90 if wind_mph <= 18.0 else 65,
            "reason": "Depth transition along channel edge; favors clean/moderate wind.",
        },
        {
            "lat": 28.6165 + d_lat,
            "lon": -95.9648 + d_lon,
            "species": "Flounder",
            "fish_group": "Flounder & Redfish / Current Cut",
            "score": 94 if tide_state in ("Incoming", "Outgoing") else 62,
            "reason": "Moving water funnels bait through constriction.",
        },
        {
            "lat": 28.6238 + d_lat,
            "lon": -95.9518 + d_lon,
            "species": "Redfish",
            "fish_group": "Redfish & Flounder / Drain",
            "score": 91 if tide_state == "Outgoing" else 68,
            "reason": "Draining margin; strong when falling tide pulls bait out.",
        },
        {
            "lat": 28.6638 + d_lat,
            "lon": -95.9558 + d_lon,
            "species": "Speckled Trout",
            "fish_group": "Speckled Trout / Shell Drift",
            "score": 86 if 5.0 <= wind_mph <= 19.0 else 67,
            "reason": "Shell/drift contour; active in steady drift conditions.",
        },
        {
            "lat": 28.6348 + d_lat + wind_d_lat,
            "lon": -95.9778 + d_lon + wind_d_lon,
            "species": "Redfish",
            "fish_group": "Redfish / Back-Bay Flat",
            "score": 88 if wind_mph >= 12.0 or tide_state == "Incoming" else 70,
            "reason": "Protected inner flat; pushes/holds fish on rising water or breeze.",
        },
    ]

    for pt in base_clusters:
        pt["dist_nm"] = calculate_nautical_miles(bay_lat, bay_lon, pt["lat"], pt["lon"])
        if pt["species"] == target_species:
            pt["score"] = min(99, pt["score"] + 4)

    return sorted(base_clusters, key=lambda x: x["score"], reverse=True)


def evaluate_spot_for_conditions(
    spot: dict,
    center_lat: float,
    center_lon: float,
    target_species: str,
    wind_mph: float,
    tide_state: str,
) -> tuple[bool, str, float]:
    dist_nm = calculate_nautical_miles(center_lat, center_lon, spot["lat"], spot["lon"])
    min_w, max_w = spot["wind_range"]
    habitat = spot["habitat"]
    tide_ok = tide_state in spot["tides"]
    sp_prob = spot.get("species_presence", {}).get(target_species, 0.5)
    sp_tag = f"{target_species} presence: {int(sp_prob * 100)}%."

    if wind_mph >= 16.0 and habitat in ("leeward_flat", "back_bay_flat") and tide_ok:
        return True, f"{sp_tag} High wind ({wind_mph:.1f} mph) & {tide_state} tide: sheltered water. {spot['note']}", dist_nm

    if tide_state in ("Incoming", "Outgoing") and habitat in ("current_cut", "marsh_drain") and tide_ok:
        return True, f"{sp_tag} {tide_state} tide: active water flow. {spot['note']}", dist_nm

    if min_w <= wind_mph <= max_w and tide_ok and sp_prob >= 0.65:
        return True, f"{sp_tag} Fits {wind_mph:.1f} mph wind & {tide_state} tide. {spot['note']}", dist_nm

    return False, f"{sp_tag} Secondary for {wind_mph:.1f} mph / {tide_state} tide. {spot['note']}", dist_nm


def build_map(
    user_lat: float,
    user_lon: float,
    bay_lat: float,
    bay_lon: float,
    is_inland: bool,
    zoom: int,
    target_species: str,
    presence_info: dict,
    selected_heatmaps: list[str],
    wind_mph: float,
    wind_dir: float,
    tide_state: str,
    show_markers: bool,
    show_condition_points: bool,
    show_bay_overlay_when_inland: bool,
    loc_source: str,
) -> tuple[folium.Map, list[dict]]:
    map_center = [bay_lat, bay_lon] if (is_inland and show_bay_overlay_when_inland) else [user_lat, user_lon]
    fishing_map = folium.Map(
        location=map_center,
        zoom_start=zoom,
        tiles="OpenStreetMap",
        control_scale=True,
    )

    user_pin_color = "blue" if presence_info["present"] else "red"
    folium.Marker(
        location=[user_lat, user_lon],
        tooltip=f"Your Location ({loc_source}) — {presence_info['status']}",
        popup=folium.Popup(
            f"<b>Your Location ({loc_source})</b><br>"
            f"Coords: {user_lat:.4f}, {user_lon:.4f}<br>"
            f"<b>{target_species}:</b> {presence_info['status']}<br>"
            f"<span>{presence_info['reason']}</span>",
            max_width=270,
        ),
        icon=folium.Icon(color=user_pin_color, icon="anchor", prefix="fa"),
    ).add_to(fishing_map)

    render_coastal_layers = (not is_inland) or show_bay_overlay_when_inland
    condition_points = build_condition_fish_points(
        bay_lat, bay_lon, target_species, wind_mph, wind_dir, tide_state
    )

    if render_coastal_layers:
        gradients = {
            "Redfish": {0.2: "blue", 0.5: "lime", 0.8: "orange", 1.0: "red"},
            "Speckled Trout": {0.2: "cyan", 0.5: "teal", 0.8: "yellow", 1.0: "magenta"},
            "Flounder": {0.2: "lightblue", 0.5: "green", 0.8: "gold", 1.0: "darkred"},
            "Bait & Current Zones": {0.2: "purple", 0.5: "blue", 0.8: "cyan", 1.0: "yellow"},
            "General Fish Activity": {0.2: "navy", 0.5: "green", 0.8: "orange", 1.0: "red"},
        }

        for sp in selected_heatmaps:
            heat_data = build_species_heatmap(sp, bay_lat, bay_lon, wind_mph, tide_state)
            HeatMap(
                heat_data,
                name=f"{sp} Heat Map",
                radius=30,
                blur=22,
                min_opacity=0.35,
                max_zoom=14,
                gradient=gradients.get(sp),
            ).add_to(fishing_map)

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
                    spot, bay_lat, bay_lon, target_species, wind_mph, tide_state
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
    return fishing_map, (condition_points if render_coastal_layers else [])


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

        target_species = st.selectbox(
            "Check Fish Presence For",
            options=["Redfish", "Speckled Trout", "Flounder"],
            index=0,
        )

        dist_to_bay_nm = calculate_nautical_miles(lat, lon, HARBOR_LAT, HARBOR_LON)
        is_inland = dist_to_bay_nm > MAX_COASTAL_RANGE_NM

        show_bay_overlay_when_inland = st.checkbox(
            "Keep Saltwater Heat Maps on Matagorda Bay",
            value=True,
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

    presence_info = check_fish_presence_at_location(
        lat=lat,
        lon=lon,
        species=target_species,
        wind_mph=wind_mph,
        tide_state=tide_state,
        temp_f=fetched["temperature"],
    )

    if presence_info["present"]:
        st.success(f"**{target_species} Presence at Current Location:** {presence_info['status']} — {presence_info['reason']}")
    else:
        st.warning(f"**{target_species} Presence at Current Location:** {presence_info['status']} — {presence_info['reason']}")

    bay_lat = HARBOR_LAT if is_inland else lat
    bay_lon = HARBOR_LON if is_inland else lon

    st.caption(
        f"Location: {loc_source} ({lat:.4f}, {lon:.4f}) | Dist to Matagorda Harbor: {dist_to_bay_nm} NM | "
        f"Air Temp: {fetched['temperature']:.1f}°F | Wind: {wind_mph:.1f} mph @ {wind_dir:.0f}° | Tide: {tide_state}"
    )

    fishing_map, condition_points = build_map(
        user_lat=lat,
        user_lon=lon,
        bay_lat=bay_lat,
        bay_lon=bay_lon,
        is_inland=is_inland,
        zoom=zoom,
        target_species=target_species,
        presence_info=presence_info,
        selected_heatmaps=selected_heatmaps,
        wind_mph=wind_mph,
        wind_dir=wind_dir,
        tide_state=tide_state,
        show_markers=show_markers,
        show_condition_points=show_condition_points,
        show_bay_overlay_when_inland=show_bay_overlay_when_inland,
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
