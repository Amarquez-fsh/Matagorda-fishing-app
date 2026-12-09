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

# Default starting view: Matagorda Bay area
DEFAULT_LAT = 28.6943
DEFAULT_LON = -95.9681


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
def fetch_weather(lat: float, lon: float) -> dict:
    fallback = {
        "temperature": 72.0,
        "windspeed": 10.0,
        "winddirection": 135.0,
    }
    try:
        url = (
            f"https://api.open-meteo.com/v1/forecast"
            f"?latitude={lat:.4f}&longitude={lon:.4f}&current_weather=true"
        )
        res = requests.get(url, timeout=6)
        res.raise_for_status()
        cur = res.json().get("current_weather", {})
        return {
            "temperature": float(cur.get("temperature", fallback["temperature"])),
            "windspeed": float(cur.get("windspeed", fallback["windspeed"])),
            "winddirection": float(cur.get("winddirection", fallback["winddirection"])),
        }
    except Exception:
        return fallback


@st.cache_data(ttl=1800)
def evaluate_fishable_water(lat: float, lon: float) -> tuple[bool, str, str]:
    """
    Determines whether (lat, lon) is over fishable water (bay, pass, shoreline, or offshore)
    and classifies the zone ('Offshore / Gulf', 'Bay / Coastal', or 'Dry Land / Non-Fishable').
    """
    # Check Open-Meteo Marine API at the exact coordinate and nearby sample points
    sample_points = [
        (lat, lon),
        offset_coords_nm(lat, lon, 1.5, 90.0),
        offset_coords_nm(lat, lon, 1.5, 135.0),
        offset_coords_nm(lat, lon, 1.5, 180.0),
    ]

    wave_hits = 0
    latest_wave = None
    for s_lat, s_lon in sample_points:
        try:
            m_url = (
                f"https://marine-api.open-meteo.com/v1/marine"
                f"?latitude={s_lat:.4f}&longitude={s_lon:.4f}&current=wave_height"
            )
            m_res = requests.get(m_url, timeout=5)
            if m_res.status_code == 200:
                wh = m_res.json().get("current", {}).get("wave_height")
                if wh is not None:
                    wave_hits += 1
                    latest_wave = float(wh)
        except Exception:
            continue

    # Check if well offshore in the Gulf of Mexico (south/southeast of Texas barrier islands)
    is_gulf_band = (25.5 <= lat <= 29.8) and (-97.6 <= lon <= -93.8)

    if wave_hits >= 1 and latest_wave is not None:
        zone = "Offshore / Gulf" if latest_wave >= 1.2 or lat < 27.65 else "Bay / Coastal"
        return (
            True,
            zone,
            f"Fishable {zone.lower()} detected near ({lat:.4f}, {lon:.4f}) — wave height: {latest_wave:.1f} m.",
        )

    # Texas/Gulf coastal bay & pass corridor (Matagorda, Port Aransas, Corpus Christi, Galveston, etc.)
    if is_gulf_band:
        # Exclude clearly inland cities like Houston/San Antonio/Austin
        dist_houston = calculate_nautical_miles(lat, lon, 29.7604, -95.3698)
        if dist_houston < 25.0 and lat > 29.62:
            return (
                False,
                "Dry Land / Non-Fishable",
                f"Inland / city area near ({lat:.4f}, {lon:.4f}) — no fish heat map shown over land.",
            )
        return (
            True,
            "Bay / Coastal",
            f"Coastal/bay fishing waters active near ({lat:.4f}, {lon:.4f}).",
        )

    return (
        False,
        "Dry Land / Non-Fishable",
        f"No fishable coastal/marine water detected at ({lat:.4f}, {lon:.4f}) — heat map hidden.",
    )


def generate_candidates_for_area(
    center_lat: float,
    center_lon: float,
    zone_type: str,
    radius_nm: float,
    wind_mph: float,
    wind_dir: float,
    water_flow: str,
) -> list[dict]:
    leeward = (wind_dir + 180.0) % 360.0
    cross_a = (wind_dir + 90.0) % 360.0
    cross_b = (wind_dir + 270.0) % 360.0

    if zone_type == "Offshore / Gulf":
        templates = [
            (135.0, 0.55, "Offshore Temperature / Current Edge", {"Redfish / Inshore": 0.45, "Trout / Pelagic & Reef": 0.92, "Flounder / Structure & Pass": 0.50}, "Offshore current/color break where pelagic predators and structure fish hold."),
            (wind_dir, 0.65, "Upwind / Downwind Drift Line", {"Redfish / Inshore": 0.40, "Trout / Pelagic & Reef": 0.88, "Flounder / Structure & Pass": 0.55}, "Active drift line along wind axis; tracks surface/midwater activity."),
            (cross_a, 0.50, "Rig / Reef / Bottom Structure Zone", {"Redfish / Inshore": 0.50, "Trout / Pelagic & Reef": 0.94, "Flounder / Structure & Pass": 0.70}, "Structure/contour edge holding fish out of heavy main current."),
            (cross_b, 0.70, "Deep Water Drop / Rips", {"Redfish / Inshore": 0.35, "Trout / Pelagic & Reef": 0.86, "Flounder / Structure & Pass": 0.60}, "Convergence/rip line concentrating baitfish."),
        ]
    else:
        templates = [
            (leeward, 0.42, "Leeward / Wind-Protected Flat or Shoreline", {"Redfish / Inshore": 0.94, "Trout / Pelagic & Reef": 0.58, "Flounder / Structure & Pass": 0.62}, "Sheltered from wind chop; holds fish when bay winds build."),
            (wind_dir, 0.52, "Windward / Bait Push Edge", {"Redfish / Inshore": 0.75, "Trout / Pelagic & Reef": 0.88, "Flounder / Structure & Pass": 0.68}, "Wind pushes bait along grass edges, shell, and shorelines."),
            (cross_a, 0.48, "Channel / Depth Breakline", {"Redfish / Inshore": 0.62, "Trout / Pelagic & Reef": 0.93, "Flounder / Structure & Pass": 0.80}, "Depth transition along channel/drop-off where fish stage."),
            (cross_b, 0.60, "Pass / Cut / Moving-Water Funnel", {"Redfish / Inshore": 0.82, "Trout / Pelagic & Reef": 0.74, "Flounder / Structure & Pass": 0.95}, "Moving water funnels bait; top spot during incoming/outgoing flow."),
            ((leeward + 35.0) % 360.0, 0.35, "Shell / Grass / Cover Margin", {"Redfish / Inshore": 0.89, "Trout / Pelagic & Reef": 0.70, "Flounder / Structure & Pass": 0.66}, "Shallow structure/margin feeding zone."),
        ]

    flow_active = water_flow in ("Incoming / Rising", "Outgoing / Falling")
    spots = []
    for brng, factor, label, fit, note in templates:
        dist_nm = round(max(0.2, radius_nm * factor), 2)
        p_lat, p_lon = offset_coords_nm(center_lat, center_lon, dist_nm, brng)

        score = 68
        if wind_mph >= 15.0 and ("Leeward" in label or "Protected" in label):
            score += 22
        elif wind_mph < 12.0 and ("Channel" in label or "Offshore" in label or "Drift" in label):
            score += 16
        if flow_active and ("Pass" in label or "Current" in label or "Break" in label):
            score += 20
        elif not flow_active and ("Protected" in label or "Margin" in label):
            score += 10

        spots.append(
            {
                "lat": p_lat,
                "lon": p_lon,
                "dist_nm": dist_nm,
                "zone_label": label,
                "species_fit": fit,
                "score": min(98, score),
                "note": note,
            }
        )

    return sorted(spots, key=lambda x: x["score"], reverse=True)


def build_heatmap_points(
    layer_name: str,
    center_lat: float,
    center_lon: float,
    radius_nm: float,
    wind_mph: float,
    wind_dir: float,
    water_flow: str,
) -> list[list[float]]:
    flow_mult = 1.2 if water_flow != "Slack / Steady" else 0.9
    wind_mult = 1.2 if wind_mph >= 14.0 else 1.0

    if layer_name == "Redfish / Inshore":
        bearings = [(wind_dir + 180.0) % 360.0, (wind_dir + 140.0) % 360.0, (wind_dir + 220.0) % 360.0, wind_dir]
        weights = [0.95 * wind_mult, 0.82 * wind_mult, 0.78 * wind_mult, 0.65]
    elif layer_name == "Trout / Pelagic & Reef":
        bearings = [(wind_dir + 90.0) % 360.0, (wind_dir + 270.0) % 360.0, (wind_dir + 45.0) % 360.0, (wind_dir + 135.0) % 360.0]
        weights = [0.92, 0.85, 0.78, 0.72]
    elif layer_name == "Flounder / Structure & Pass":
        bearings = [(wind_dir + 270.0) % 360.0, (wind_dir + 90.0) % 360.0, (wind_dir + 315.0) % 360.0, (wind_dir + 180.0) % 360.0]
        weights = [0.95 * flow_mult, 0.82 * flow_mult, 0.75 * flow_mult, 0.62]
    elif layer_name == "Bait & Current Zones":
        bearings = [wind_dir, (wind_dir + 90.0) % 360.0, (wind_dir + 270.0) % 360.0, (wind_dir + 180.0) % 360.0]
        weights = [0.92 * flow_mult, 0.82, 0.80 * flow_mult, 0.68]
    else:
        bearings = [(wind_dir + 180.0) % 360.0, (wind_dir + 90.0) % 360.0, wind_dir, (wind_dir + 270.0) % 360.0]
        weights = [0.90 * wind_mult, 0.85, 0.78, 0.82 * flow_mult]

    heat_pts = [
        [round(center_lat, 5), round(center_lon, 5), 0.65],
    ]
    for idx, (brng, w) in enumerate(zip(bearings, weights), start=1):
        d_nm = max(0.15, radius_nm * (0.22 + 0.14 * idx))
        p_lat, p_lon = offset_coords_nm(center_lat, center_lon, d_nm, brng)
        heat_pts.append([p_lat, p_lon, round(min(1.0, max(0.2, w)), 3)])

    return heat_pts


def evaluate_fish_presence(
    fish_type: str,
    has_water: bool,
    zone_type: str,
    spots: list[dict],
    wind_mph: float,
    water_flow: str,
    temp_f: float,
) -> dict:
    if not has_water:
        return {
            "present": False,
            "confidence": 0,
            "label": "No Fish Habitat Here",
            "detail": f"Zone classified as {zone_type}. Heat map and fish markers are hidden.",
        }

    top = spots[0]
    fit = top["species_fit"].get(fish_type, 0.65)
    temp_adj = -12 if (temp_f < 45.0 or temp_f > 95.0) else 0
    pct = int(max(20, min(97, round((fit * 100 * 0.55) + (top["score"] * 0.45) + temp_adj))))

    return {
        "present": pct >= 55,
        "confidence": pct,
        "label": f"Fish Likely Present ({pct}%)" if pct >= 55 else f"Moderate / Lower Activity ({pct}%)",
        "detail": (
            f"Area: {zone_type} | Top zone: {top['zone_label']} at `{top['lat']:.4f}, {top['lon']:.4f}` "
            f"({top['dist_nm']} NM) | Wind {wind_mph:.1f} mph, {temp_f:.1f}°F, {water_flow.lower()}."
        ),
    }


def create_map(
    center_lat: float,
    center_lon: float,
    zoom: int,
    has_water: bool,
    zone_type: str,
    selected_layers: list[str],
    spots: list[dict],
    radius_nm: float,
    wind_mph: float,
    wind_dir: float,
    water_flow: str,
    presence: dict,
    fish_type: str,
    show_markers: bool,
    show_coords: bool,
) -> folium.Map:
    m = folium.Map(
        location=[center_lat, center_lon],
        zoom_start=zoom,
        tiles="OpenStreetMap",
        control_scale=True,
    )

    folium.Marker(
        location=[center_lat, center_lon],
        tooltip=f"Viewed Area ({center_lat:.4f}, {center_lon:.4f})",
        popup=folium.Popup(
            f"<b>Viewed Area</b><br>"
            f"Coords: {center_lat:.4f}, {center_lon:.4f}<br>"
            f"Zone: {zone_type}<br>"
            f"<b>{fish_type}:</b> {presence['label']}",
            max_width=260,
        ),
        icon=folium.Icon(
            color="gray" if not has_water else ("blue" if presence["present"] else "orange"),
            icon="crosshairs",
            prefix="fa",
        ),
    ).add_to(m)

    if not has_water:
        return m

    color_maps = {
        "Redfish / Inshore": {0.2: "blue", 0.5: "lime", 0.8: "orange", 1.0: "red"},
        "Trout / Pelagic & Reef": {0.2: "cyan", 0.5: "teal", 0.8: "yellow", 1.0: "magenta"},
        "Flounder / Structure & Pass": {0.2: "lightblue", 0.5: "green", 0.8: "gold", 1.0: "darkred"},
        "Bait & Current Zones": {0.2: "purple", 0.5: "blue", 0.8: "cyan", 1.0: "yellow"},
        "General Fish Activity": {0.2: "navy", 0.5: "green", 0.8: "orange", 1.0: "red"},
    }

    for layer in selected_layers:
        pts = build_heatmap_points(
            layer, center_lat, center_lon, radius_nm, wind_mph, wind_dir, water_flow
        )
        if pts:
            HeatMap(
                pts,
                name=f"{layer} Heat Map",
                radius=32,
                blur=24,
                min_opacity=0.4,
                max_zoom=16,
                gradient=color_maps.get(layer),
            ).add_to(m)

    if show_coords:
        for idx, pt in enumerate(spots, start=1):
            c_hex = "#dc2626" if pt["score"] >= 80 else "#d97706"
            html = (
                f"<div style='font-family:sans-serif;font-size:13px;'>"
                f"<strong>#{idx} {pt['zone_label']}</strong><br>"
                f"Score: {pt['score']}/100 | Dist: {pt['dist_nm']} NM<br>"
                f"Coords: {pt['lat']:.4f}, {pt['lon']:.4f}<br>"
                f"<span>{pt['note']}</span>"
                f"</div>"
            )
            folium.CircleMarker(
                location=[pt["lat"], pt["lon"]],
                radius=7,
                color=c_hex,
                weight=2,
                fill=True,
                fill_color=c_hex,
                fill_opacity=0.82,
                tooltip=f"Score {pt['score']} | {pt['lat']:.4f}, {pt['lon']:.4f}",
                popup=folium.Popup(html, max_width=270),
            ).add_to(m)

    if show_markers:
        for idx, spot in enumerate(spots, start=1):
            good = spot["score"] >= 75
            m_hex = "#16a34a" if good else "#64748b"
            html = (
                f"<div style='font-family:sans-serif;font-size:13px;'>"
                f"<strong>Spot #{idx}: {'Strong Match' if good else 'Secondary'}</strong><br>"
                f"Zone: {spot['zone_label']}<br>"
                f"Coords: {spot['lat']:.4f}, {spot['lon']:.4f} ({spot['dist_nm']} NM)<br>"
                f"<span>{spot['note']}</span>"
                f"</div>"
            )
            folium.CircleMarker(
                location=[spot["lat"], spot["lon"]],
                radius=10 if good else 7,
                color=m_hex,
                weight=2,
                fill=True,
                fill_color=m_hex,
                fill_opacity=0.9,
                tooltip=f"{'Strong Match' if good else 'Secondary'} ({spot['dist_nm']} NM)",
                popup=folium.Popup(html, max_width=270),
            ).add_to(m)

    folium.LayerControl(collapsed=False).add_to(m)
    return m


def main() -> None:
    st.title("Tactical Fishing Map")

    if "view_lat" not in st.session_state:
        st.session_state.view_lat = DEFAULT_LAT
    if "view_lon" not in st.session_state:
        st.session_state.view_lon = DEFAULT_LON
    if "gps_used" not in st.session_state:
        st.session_state.gps_used = False

    with st.sidebar:
        st.header("Area & Condition Controls")
        use_gps = st.checkbox("Use Device GPS Location", value=False)

        if use_gps:
            geo = get_geolocation()
            if geo and "coords" in geo and not st.session_state.gps_used:
                st.session_state.view_lat = float(geo["coords"]["latitude"])
                st.session_state.view_lon = float(geo["coords"]["longitude"])
                st.session_state.gps_used = True
        else:
            st.session_state.gps_used = False

        lat_in = st.number_input(
            "Latitude",
            value=round(float(st.session_state.view_lat), 4),
            format="%.4f",
            step=0.0100,
            key="sb_lat",
        )
        lon_in = st.number_input(
            "Longitude",
            value=round(float(st.session_state.view_lon), 4),
            format="%.4f",
            step=0.0100,
            key="sb_lon",
        )

        if abs(lat_in - st.session_state.view_lat) > 1e-4 or abs(
            lon_in - st.session_state.view_lon
        ) > 1e-4:
            st.session_state.view_lat = lat_in
            st.session_state.view_lon = lon_in

        radius_nm = st.slider(
            "Scan Radius (NM)",
            min_value=0.5,
            max_value=20.0,
            value=4.0,
            step=0.5,
        )

        fish_type = st.selectbox(
            "Target Fish Type",
            options=[
                "Redfish / Inshore",
                "Trout / Pelagic & Reef",
                "Flounder / Structure & Pass",
            ],
            index=0,
        )

        selected_layers = st.multiselect(
            "Heat Map Layers",
            options=[
                "Redfish / Inshore",
                "Trout / Pelagic & Reef",
                "Flounder / Structure & Pass",
                "Bait & Current Zones",
                "General Fish Activity",
            ],
            default=[
                "Redfish / Inshore",
                "Trout / Pelagic & Reef",
                "Bait & Current Zones",
                "General Fish Activity",
            ],
        )

        water_flow = st.selectbox(
            "Water / Tide Movement",
            options=["Incoming / Rising", "Outgoing / Falling", "Slack / Steady"],
            index=0,
        )

        weather = fetch_weather(st.session_state.view_lat, st.session_state.view_lon)

        wind_mph = st.slider(
            "Wind Speed (mph)",
            min_value=0.0,
            max_value=35.0,
            value=min(35.0, max(0.0, round(weather["windspeed"], 1))),
            step=0.5,
        )
        wind_dir = st.slider(
            "Wind Direction (deg)",
            min_value=0.0,
            max_value=360.0,
            value=min(360.0, max(0.0, round(weather["winddirection"], 0))),
            step=5.0,
        )
        zoom = st.slider("Map Zoom", min_value=7, max_value=15, value=11)
        show_coords = st.checkbox("Show Condition Fish Coordinates", value=True)
        show_markers = st.checkbox("Show Condition Spot Markers", value=True)

    active_lat = float(st.session_state.view_lat)
    active_lon = float(st.session_state.view_lon)

    has_water, zone_type, water_msg = evaluate_fishable_water(active_lat, active_lon)
    spots = generate_candidates_for_area(
        center_lat=active_lat,
        center_lon=active_lon,
        zone_type=zone_type,
        radius_nm=radius_nm,
        wind_mph=wind_mph,
        wind_dir=wind_dir,
        water_flow=water_flow,
    )
    presence = evaluate_fish_presence(
        fish_type=fish_type,
        has_water=has_water,
        zone_type=zone_type,
        spots=spots,
        wind_mph=wind_mph,
        water_flow=water_flow,
        temp_f=weather["temperature"],
    )

    if not has_water:
        st.warning(f"**{presence['label']}:** {water_msg} {presence['detail']}")
    elif presence["present"]:
        st.success(f"**{fish_type} — {presence['label']}:** {presence['detail']}")
    else:
        st.info(f"**{fish_type} — {presence['label']}:** {presence['detail']}")

    st.caption(
        f"Area: {zone_type} ({active_lat:.4f}, {active_lon:.4f}) | "
        f"Air Temp: {weather['temperature']:.1f}°F | Wind: {wind_mph:.1f} mph @ {wind_dir:.0f}° | Flow: {water_flow}"
    )

    fishing_map = create_map(
        center_lat=active_lat,
        center_lon=active_lon,
        zoom=zoom,
        has_water=has_water,
        zone_type=zone_type,
        selected_layers=selected_layers,
        spots=spots,
        radius_nm=radius_nm,
        wind_mph=wind_mph,
        wind_dir=wind_dir,
        water_flow=water_flow,
        presence=presence,
        fish_type=fish_type,
        show_markers=show_markers,
        show_coords=show_coords,
    )

    map_state = st_folium(
        fishing_map,
        key="tactical_fishing_map",
        width="100%",
        height=560,
        returned_objects=["center", "last_object_clicked"],
    )

    if isinstance(map_state, dict):
        c = map_state.get("center")
        if isinstance(c, dict) and "lat" in c and "lng" in c:
            moved_lat = float(c["lat"])
            moved_lon = float(c["lng"])
            if calculate_nautical_miles(active_lat, active_lon, moved_lat, moved_lon) >= 0.25:
                st.session_state.view_lat = moved_lat
                st.session_state.view_lon = moved_lon

    if has_water and show_coords and spots:
        with st.expander("Condition-Driven Fish Coordinates (Lat / Lon)"):
            for idx, pt in enumerate(spots, start=1):
                st.write(
                    f"**#{idx} — {pt['zone_label']}** | Score: **{pt['score']}/100** | "
                    f"Coords: `{pt['lat']:.4f}, {pt['lon']:.4f}` ({pt['dist_nm']} NM) — {pt['note']}"
                )


if __name__ == "__main__":
    main()
