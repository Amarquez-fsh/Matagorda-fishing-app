import math
import folium
from folium.plugins import HeatMap
import requests
import streamlit as st
from streamlit_folium import st_folium
from streamlit_js_eval import get_geolocation

st.set_page_config(
    page_title="Tactical Fishing Map",
    layout="wide",
    initial_sidebar_state="expanded",
)

DEFAULT_LAT = 27.8339
DEFAULT_LON = -97.0611

LUBBOCK_LAT = 33.5779
LUBBOCK_LON = -101.8552
LUBBOCK_EXCLUSION_NM = 35.0


def calculate_nautical_miles(
    lat1: float, lon1: float, lat2: float, lon2: float
) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, [lat1, lon1, lat2, lon2])
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    )
    c = 2 * math.asin(math.sqrt(a))
    return round(c * 3440.065, 1)


def offset_coords_nm(
    lat: float, lon: float, distance_nm: float, bearing_deg: float
) -> tuple[float, float]:
    lat_r = math.radians(lat)
    lon_r = math.radians(lon)
    brng_r = math.radians(bearing_deg)
    ang_dist = distance_nm / 3440.065

    new_lat_r = math.asin(
        math.sin(lat_r) * math.cos(ang_dist)
        + math.cos(lat_r) * math.sin(ang_dist) * math.cos(brng_r)
    )
    new_lon_r = lon_r + math.atan2(
        math.sin(brng_r) * math.sin(ang_dist) * math.cos(lat_r),
        math.cos(ang_dist) - math.sin(lat_r) * math.sin(new_lat_r),
    )
    return round(math.degrees(new_lat_r), 5), round(math.degrees(new_lon_r), 5)


@st.cache_data(ttl=1800)
def check_water_and_conditions(lat: float, lon: float) -> dict:
    result = {
        "temperature": 72.0,
        "windspeed": 10.0,
        "winddirection": 135.0,
        "has_water": False,
        "reason": "Checking location...",
    }

    try:
        weather_url = (
            f"https://api.open-meteo.com/v1/forecast"
            f"?latitude={lat}&longitude={lon}&current_weather=true"
        )
        w_res = requests.get(weather_url, timeout=6)
        w_res.raise_for_status()
        current = w_res.json().get("current_weather", {})
        result["temperature"] = float(
            current.get("temperature", result["temperature"])
        )
        result["windspeed"] = float(current.get("windspeed", result["windspeed"]))
        result["winddirection"] = float(
            current.get("winddirection", result["winddirection"])
        )
    except Exception:
        pass

    dist_lubbock = calculate_nautical_miles(lat, lon, LUBBOCK_LAT, LUBBOCK_LON)
    if dist_lubbock <= LUBBOCK_EXCLUSION_NM:
        result["has_water"] = False
        result["reason"] = (
            f"Location ({lat:.4f}, {lon:.4f}) is in the Lubbock area ({dist_lubbock} NM away). "
            "No fish habitat heat map shown here."
        )
        return result

    try:
        marine_url = (
            f"https://marine-api.open-meteo.com/v1/marine"
            f"?latitude={lat}&longitude={lon}&current=wave_height"
        )
        m_res = requests.get(marine_url, timeout=6)
        if m_res.status_code == 200:
            m_data = m_res.json()
            wave_val = m_data.get("current", {}).get("wave_height")
            if wave_val is not None:
                result["has_water"] = True
                result["reason"] = (
                    f"Coastal/marine water detected near ({lat:.4f}, {lon:.4f}) "
                    f"(wave height: {wave_val} m)."
                )
                return result
    except Exception:
        pass

    if 25.0 <= lat <= 30.5 and -98.0 <= lon <= -93.5:
        result["has_water"] = True
        result["reason"] = (
            f"Coastal zone active near ({lat:.4f}, {lon:.4f}). "
            "Generating heat map and condition points for this area."
        )
        return result

    result["has_water"] = False
    result["reason"] = (
        f"No coastal/marine fishing zone detected at ({lat:.4f}, {lon:.4f}). "
        "Heat map hidden for this area."
    )
    return result


def generate_area_candidates(
    center_lat: float,
    center_lon: float,
    radius_nm: float,
    wind_mph: float,
    wind_dir: float,
    water_flow: str,
) -> list[dict]:
    leeward_bearing = (wind_dir + 180.0) % 360.0
    cross_a = (wind_dir + 90.0) % 360.0
    cross_b = (wind_dir + 270.0) % 360.0

    specs = [
        {
            "bearing": leeward_bearing,
            "dist_factor": 0.40,
            "zone_type": "Leeward / Wind-Sheltered Pocket",
            "species_fit": {
                "Redfish / Inshore": 0.92,
                "Trout / Open & Edge": 0.55,
                "Flounder / Pass & Cut": 0.58,
            },
            "note": "Sheltered from direct wind chop; holds fish when wind builds.",
        },
        {
            "bearing": wind_dir,
            "dist_factor": 0.50,
            "zone_type": "Windward / Bait Push Zone",
            "species_fit": {
                "Redfish / Inshore": 0.74,
                "Trout / Open & Edge": 0.86,
                "Flounder / Pass & Cut": 0.65,
            },
            "note": "Wind pushes bait along edges, jetties, and shorelines.",
        },
        {
            "bearing": cross_a,
            "dist_factor": 0.48,
            "zone_type": "Channel / Depth Transition",
            "species_fit": {
                "Redfish / Inshore": 0.60,
                "Trout / Open & Edge": 0.93,
                "Flounder / Pass & Cut": 0.78,
            },
            "note": "Depth breakline where predators stage along moving water.",
        },
        {
            "bearing": cross_b,
            "dist_factor": 0.60,
            "zone_type": "Pass / Current Funnel",
            "species_fit": {
                "Redfish / Inshore": 0.78,
                "Trout / Open & Edge": 0.72,
                "Flounder / Pass & Cut": 0.94,
            },
            "note": "Strong flow corridor; concentrates bait and ambush fish.",
        },
        {
            "bearing": (leeward_bearing + 35.0) % 360.0,
            "dist_factor": 0.32,
            "zone_type": "Flat / Grass & Structure Edge",
            "species_fit": {
                "Redfish / Inshore": 0.88,
                "Trout / Open & Edge": 0.66,
                "Flounder / Pass & Cut": 0.62,
            },
            "note": "Shallow margin; productive across light-to-moderate wind.",
        },
        {
            "bearing": (wind_dir + 45.0) % 360.0,
            "dist_factor": 0.70,
            "zone_type": "Outward Reef / Drift Line",
            "species_fit": {
                "Redfish / Inshore": 0.58,
                "Trout / Open & Edge": 0.85,
                "Flounder / Pass & Cut": 0.74,
            },
            "note": "Drift/structure contour; responds to wind drift and tide.",
        },
    ]

    results = []
    for s in specs:
        dist_nm = round(max(0.15, radius_nm * s["dist_factor"]), 2)
        p_lat, p_lon = offset_coords_nm(center_lat, center_lon, dist_nm, s["bearing"])

        score = 65
        if wind_mph >= 15.0 and "Leeward" in s["zone_type"]:
            score += 24
        elif wind_mph < 12.0 and (
            "Channel" in s["zone_type"] or "Reef" in s["zone_type"]
        ):
            score += 18

        if (
            water_flow in ("Incoming / Rising", "Outgoing / Falling")
            and "Pass" in s["zone_type"]
        ):
            score += 22
        elif water_flow == "Slack / Steady" and "Flat" in s["zone_type"]:
            score += 12

        results.append(
            {
                "lat": p_lat,
                "lon": p_lon,
                "dist_nm": dist_nm,
                "zone_type": s["zone_type"],
                "species_fit": s["species_fit"],
                "score": min(98, score),
                "note": s["note"],
            }
        )

    return sorted(results, key=lambda x: x["score"], reverse=True)


def build_area_heatmap(
    layer_name: str,
    center_lat: float,
    center_lon: float,
    radius_nm: float,
    wind_mph: float,
    wind_dir: float,
    water_flow: str,
) -> list[list[float]]:
    flow_boost = 1.2 if water_flow != "Slack / Steady" else 0.9
    wind_boost = 1.2 if wind_mph >= 14.0 else 1.0

    if layer_name == "Redfish / Inshore":
        bearings = [
            (wind_dir + 180.0) % 360.0,
            (wind_dir + 145.0) % 360.0,
            (wind_dir + 215.0) % 360.0,
            wind_dir,
        ]
        weights = [0.95 * wind_boost, 0.82 * wind_boost, 0.76 * wind_boost, 0.65]
    elif layer_name == "Trout / Open & Edge":
        bearings = [
            (wind_dir + 90.0) % 360.0,
            (wind_dir + 270.0) % 360.0,
            (wind_dir + 45.0) % 360.0,
            (wind_dir + 135.0) % 360.0,
        ]
        weights = [0.92, 0.85, 0.78, 0.70]
    elif layer_name == "Flounder / Pass & Cut":
        bearings = [
            (wind_dir + 270.0) % 360.0,
            (wind_dir + 90.0) % 360.0,
            (wind_dir + 315.0) % 360.0,
            (wind_dir + 180.0) % 360.0,
        ]
        weights = [0.95 * flow_boost, 0.82 * flow_boost, 0.74 * flow_boost, 0.60]
    elif layer_name == "Bait & Current Zones":
        bearings = [
            wind_dir,
            (wind_dir + 90.0) % 360.0,
            (wind_dir + 270.0) % 360.0,
            (wind_dir + 180.0) % 360.0,
        ]
        weights = [0.92 * flow_boost, 0.82, 0.80 * flow_boost, 0.68]
    else:
        bearings = [
            (wind_dir + 180.0) % 360.0,
            (wind_dir + 90.0) % 360.0,
            wind_dir,
            (wind_dir + 270.0) % 360.0,
        ]
        weights = [0.90 * wind_boost, 0.85, 0.78, 0.82 * flow_boost]

    pts = [[center_lat, center_lon, 0.55]]
    for idx, (brng, w) in enumerate(zip(bearings, weights), start=1):
        d_nm = max(0.12, radius_nm * (0.22 + 0.15 * idx))
        p_lat, p_lon = offset_coords_nm(center_lat, center_lon, d_nm, brng)
        pts.append([p_lat, p_lon, min(1.0, round(w, 3))])
    return pts


def evaluate_presence(
    fish_group: str,
    candidates: list[dict],
    wind_mph: float,
    water_flow: str,
    temp_f: float,
) -> dict:
    top_spot = candidates[0]
    fit = top_spot["species_fit"].get(fish_group, 0.65)
    cond_score = top_spot["score"]
    temp_penalty = 12 if (temp_f < 45.0 or temp_f > 95.0) else 0
    combined = int(
        max(15, min(97, round((fit * 100 * 0.55) + (cond_score * 0.45) - temp_penalty)))
    )
    likely = combined >= 55

    return {
        "likely": likely,
        "confidence": combined,
        "status": f"Fish Likely Here ({combined}%)"
        if likely
        else f"Lower Activity ({combined}%)",
        "reason": (
            f"Strongest local zone is {top_spot['zone_type']} at "
            f"`{top_spot['lat']:.4f}, {top_spot['lon']:.4f}` ({top_spot['dist_nm']} NM) "
            f"under {wind_mph:.1f} mph wind, {temp_f:.1f}°F, and {water_flow.lower()}."
        ),
    }


def build_map(
    center_lat: float,
    center_lon: float,
    zoom: int,
    has_water: bool,
    selected_heatmaps: list[str],
    candidates: list[dict],
    radius_nm: float,
    wind_mph: float,
    wind_dir: float,
    water_flow: str,
    presence_info: dict,
    fish_group: str,
    show_markers: bool,
    show_condition_points: bool,
    loc_source: str,
) -> folium.Map:
    fishing_map = folium.Map(
        location=[center_lat, center_lon],
        zoom_start=zoom,
        tiles="OpenStreetMap",
        control_scale=True,
    )

    folium.Marker(
        location=[center_lat, center_lon],
        tooltip=f"Active Area Center ({loc_source})",
        popup=folium.Popup(
            f"<b>Active Area Center ({loc_source})</b><br>"
            f"Coords: {center_lat:.4f}, {center_lon:.4f}<br>"
            f"Wind: {wind_mph:.1f} mph @ {wind_dir:.0f}°",
            max_width=250,
        ),
        icon=folium.Icon(
            color="gray"
            if not has_water
            else ("blue" if presence_info["likely"] else "orange"),
            icon="crosshairs",
            prefix="fa",
        ),
    ).add_to(fishing_map)

    if not has_water:
        return fishing_map

    gradients = {
        "Redfish / Inshore": {0.2: "blue", 0.5: "lime", 0.8: "orange", 1.0: "red"},
        "Trout / Open & Edge": {0.2: "cyan", 0.5: "teal", 0.8: "yellow", 1.0: "magenta"},
        "Flounder / Pass & Cut": {0.2: "lightblue", 0.5: "green", 0.8: "gold", 1.0: "darkred"},
        "Bait & Current Zones": {0.2: "purple", 0.5: "blue", 0.8: "cyan", 1.0: "yellow"},
        "General Fish Activity": {0.2: "navy", 0.5: "green", 0.8: "orange", 1.0: "red"},
    }

    for layer in selected_heatmaps:
        heat_data = build_area_heatmap(
            layer, center_lat, center_lon, radius_nm, wind_mph, wind_dir, water_flow
        )
        HeatMap(
            heat_data,
            name=f"{layer} Heat Map",
            radius=30,
            blur=22,
            min_opacity=0.35,
            max_zoom=15,
            gradient=gradients.get(layer),
        ).add_to(fishing_map)

    if show_condition_points:
        for idx, pt in enumerate(candidates, start=1):
            pt_color = "#dc2626" if pt["score"] >= 80 else "#d97706"
            popup_html = (
                f"<div style='font-family:sans-serif;font-size:13px;'>"
                f"<strong>#{idx} {pt['zone_type']}</strong><br>"
                f"Condition Score: {pt['score']}/100 | Dist: {pt['dist_nm']} NM<br>"
                f"Coords: {pt['lat']:.4f}, {pt['lon']:.4f}<br>"
                f"<span>{pt['note']}</span>"
                f"</div>"
            )
            folium.CircleMarker(
                location=[pt["lat"], pt["lon"]],
                radius=7,
                color=pt_color,
                weight=2,
                fill=True,
                fill_color=pt_color,
                fill_opacity=0.78,
                tooltip=f"Score {pt['score']} | {pt['lat']:.4f}, {pt['lon']:.4f}",
                popup=folium.Popup(popup_html, max_width=270),
            ).add_to(fishing_map)

    if show_markers:
        for idx, spot in enumerate(candidates, start=1):
            is_good = spot["score"] >= 75
            marker_color = "#16a34a" if is_good else "#64748b"
            radius_px = 10 if is_good else 7
            status_label = "Strong Condition Match" if is_good else "Secondary Option"

            popup_html = (
                f"<div style='font-family:sans-serif;font-size:13px;'>"
                f"<strong>Spot #{idx}: {status_label}</strong><br>"
                f"Zone: {spot['zone_type']}<br>"
                f"Coords: {spot['lat']:.4f}, {spot['lon']:.4f} ({spot['dist_nm']} NM)<br>"
                f"<span>{spot['note']}</span>"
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
                tooltip=f"{status_label} ({spot['dist_nm']} NM)",
                popup=folium.Popup(popup_html, max_width=270),
            ).add_to(fishing_map)

    folium.LayerControl(collapsed=False).add_to(fishing_map)
    return fishing_map


def main() -> None:
    st.title("Tactical Fishing Map")

    if "active_lat" not in st.session_state:
        st.session_state.active_lat = DEFAULT_LAT
    if "active_lon" not in st.session_state:
        st.session_state.active_lon = DEFAULT_LON
    if "gps_applied" not in st.session_state:
        st.session_state.gps_applied = False

    with st.sidebar:
        st.header("Area & Condition Controls")
        follow_map_pan = st.checkbox("Follow Map Pan / Movement", value=True)
        use_device_gps = st.checkbox("Use Device GPS Location", value=False)

        loc_source = "Map / Manual"
        if use_device_gps:
            geo = get_geolocation()
            if geo and "coords" in geo and not st.session_state.gps_applied:
                st.session_state.active_lat = float(geo["coords"]["latitude"])
                st.session_state.active_lon = float(geo["coords"]["longitude"])
                st.session_state.gps_applied = True
                loc_source = "Device GPS"
            elif geo and "coords" in geo:
                loc_source = "Device GPS"
        else:
            st.session_state.gps_applied = False

        lat = st.number_input(
            "Latitude",
            value=round(float(st.session_state.active_lat), 4),
            format="%.4f",
            step=0.0050,
            key="lat_input",
        )
        lon = st.number_input(
            "Longitude",
            value=round(float(st.session_state.active_lon), 4),
            format="%.4f",
            step=0.0050,
            key="lon_input",
        )

        if abs(lat - st.session_state.active_lat) > 1e-5 or abs(
            lon - st.session_state.active_lon
        ) > 1e-5:
            st.session_state.active_lat = lat
            st.session_state.active_lon = lon

        radius_nm = st.slider(
            "Scan Radius (NM)",
            min_value=0.5,
            max_value=15.0,
            value=3.0,
            step=0.5,
        )

        fish_group = st.selectbox(
            "Target Fish Type",
            options=["Redfish / Inshore", "Trout / Open & Edge", "Flounder / Pass & Cut"],
            index=0,
        )

        selected_heatmaps = st.multiselect(
            "Heat Map Layers",
            options=[
                "Redfish / Inshore",
                "Trout / Open & Edge",
                "Flounder / Pass & Cut",
                "Bait & Current Zones",
                "General Fish Activity",
            ],
            default=["Redfish / Inshore", "Trout / Open & Edge", "Bait & Current Zones"],
        )

        water_flow = st.selectbox(
            "Water / Tide Movement",
            options=["Incoming / Rising", "Outgoing / Falling", "Slack / Steady"],
            index=0,
        )

        cond = check_water_and_conditions(
            st.session_state.active_lat, st.session_state.active_lon
        )

        wind_mph = st.slider(
            "Wind Speed (mph)",
            min_value=0.0,
            max_value=35.0,
            value=min(35.0, max(0.0, round(cond["windspeed"], 1))),
            step=0.5,
        )
        wind_dir = st.slider(
            "Wind Direction (deg)",
            min_value=0.0,
            max_value=360.0,
            value=min(360.0, max(0.0, round(cond["winddirection"], 0))),
            step=5.0,
        )
        zoom = st.slider("Map Zoom", min_value=8, max_value=15, value=12)
        show_condition_points = st.checkbox("Show Condition Coordinates", value=True)
        show_markers = st.checkbox("Show General Spot Markers", value=True)

    active_lat = st.session_state.active_lat
    active_lon = st.session_state.active_lon
    has_water = cond["has_water"]

    candidates = generate_area_candidates(
        center_lat=active_lat,
        center_lon=active_lon,
        radius_nm=radius_nm,
        wind_mph=wind_mph,
        wind_dir=wind_dir,
        water_flow=water_flow,
    )
    presence_info = evaluate_presence(
        fish_group=fish_group,
        candidates=candidates,
        wind_mph=wind_mph,
        water_flow=water_flow,
        temp_f=cond["temperature"],
    )

    if not has_water:
        st.warning(f"**No Fish Heat Map Shown:** {cond['reason']}")
    elif presence_info["likely"]:
        st.success(
            f"**{fish_group} Assessment:** {presence_info['status']} — {presence_info['reason']}"
        )
    else:
        st.info(
            f"**{fish_group} Assessment:** {presence_info['status']} — {presence_info['reason']}"
        )

    st.caption(
        f"Active Area: {loc_source} ({active_lat:.4f}, {active_lon:.4f}) | "
        f"Air Temp: {cond['temperature']:.1f}°F | Wind: {wind_mph:.1f} mph @ {wind_dir:.0f}° | Flow: {water_flow}"
    )

    fishing_map = build_map(
        center_lat=active_lat,
        center_lon=active_lon,
        zoom=zoom,
        has_water=has_water,
        selected_heatmaps=selected_heatmaps,
        candidates=candidates,
        radius_nm=radius_nm,
        wind_mph=wind_mph,
        wind_dir=wind_dir,
        water_flow=water_flow,
        presence_info=presence_info,
        fish_group=fish_group,
        show_markers=show_markers,
        show_condition_points=show_condition_points,
        loc_source=loc_source,
    )

    map_output = st_folium(
        fishing_map,
        width="100%",
        height=560,
        returned_objects=["center", "last_object_clicked"],
    )

    if follow_map_pan and isinstance(map_output, dict):
        center_obj = map_output.get("center")
        if (
            isinstance(center_obj, dict)
            and "lat" in center_obj
            and "lng" in center_obj
        ):
            new_lat = float(center_obj["lat"])
            new_lon = float(center_obj["lng"])
            if calculate_nautical_miles(active_lat, active_lon, new_lat, new_lon) >= 0.05:
                st.session_state.active_lat = new_lat
                st.session_state.active_lon = new_lon
                st.rerun()

    if has_water and show_condition_points and candidates:
        with st.expander("Condition-Driven Fish Coordinates (Lat / Lon)"):
            for idx, pt in enumerate(candidates, start=1):
                st.write(
                    f"**#{idx} — {pt['zone_type']}** | Score: **{pt['score']}/100** | "
                    f"Coords: `{pt['lat']:.4f}, {pt['lon']:.4f}` ({pt['dist_nm']} NM) — {pt['note']}"
                )


if __name__ == "__main__":
    main()
