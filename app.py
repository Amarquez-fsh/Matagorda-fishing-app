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

COASTAL_ANCHOR_LAT = 28.6943
COASTAL_ANCHOR_LON = -95.9681
LUBBOCK_LAT = 33.5779
LUBBOCK_LON = -101.8552
MAX_COASTAL_DISTANCE_NM = 60.0
LUBBOCK_EXCLUSION_RADIUS_NM = 35.0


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


def is_in_lubbock_or_inland(lat: float, lon: float) -> tuple[bool, str]:
    dist_lubbock_nm = calculate_nautical_miles(lat, lon, LUBBOCK_LAT, LUBBOCK_LON)
    dist_coast_nm = calculate_nautical_miles(
        lat, lon, COASTAL_ANCHOR_LAT, COASTAL_ANCHOR_LON
    )

    if dist_lubbock_nm <= LUBBOCK_EXCLUSION_RADIUS_NM:
        return (
            True,
            f"Current location ({lat:.4f}, {lon:.4f}) is in the Lubbock area ({dist_lubbock_nm} NM from Lubbock). "
            "Heat maps and fishing spot markers are hidden so nothing is plotted over city streets.",
        )

    if dist_coast_nm > MAX_COASTAL_DISTANCE_NM:
        return (
            True,
            f"Current location ({lat:.4f}, {lon:.4f}) is {dist_coast_nm} NM from coastal waters. "
            "Heat maps and spot markers are hidden outside fishing areas.",
        )

    return False, f"Active fishing area ({dist_coast_nm} NM from coast anchor)."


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


def generate_local_candidates(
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
            "dist_factor": 0.45,
            "zone_type": "Leeward / Wind-Sheltered Pocket",
            "species_fit": {
                "Inshore / Shallow": 0.90,
                "Edge / Drop-Off": 0.55,
                "Current / Channel": 0.50,
            },
            "note": "Sheltered from direct wind chop; holds fish when wind picks up.",
        },
        {
            "bearing": wind_dir,
            "dist_factor": 0.55,
            "zone_type": "Windward / Chop & Bait Push",
            "species_fit": {
                "Inshore / Shallow": 0.72,
                "Edge / Drop-Off": 0.85,
                "Current / Channel": 0.65,
            },
            "note": "Wind pushes surface bait toward edges and banks.",
        },
        {
            "bearing": cross_a,
            "dist_factor": 0.50,
            "zone_type": "Breakline / Depth Transition",
            "species_fit": {
                "Inshore / Shallow": 0.60,
                "Edge / Drop-Off": 0.92,
                "Current / Channel": 0.75,
            },
            "note": "Depth/structure transition where fish stage near cover.",
        },
        {
            "bearing": cross_b,
            "dist_factor": 0.65,
            "zone_type": "Flow / Channel Corridor",
            "species_fit": {
                "Inshore / Shallow": 0.50,
                "Edge / Drop-Off": 0.75,
                "Current / Channel": 0.93,
            },
            "note": "Active water corridor; concentrates feeding fish during movement.",
        },
        {
            "bearing": (leeward_bearing + 35.0) % 360.0,
            "dist_factor": 0.35,
            "zone_type": "Near-Shore / Cover Margin",
            "species_fit": {
                "Inshore / Shallow": 0.86,
                "Edge / Drop-Off": 0.68,
                "Current / Channel": 0.52,
            },
            "note": "Close-in margin; productive in light-to-moderate conditions.",
        },
        {
            "bearing": (wind_dir + 45.0) % 360.0,
            "dist_factor": 0.75,
            "zone_type": "Outward Point / Drift Zone",
            "species_fit": {
                "Inshore / Shallow": 0.55,
                "Edge / Drop-Off": 0.84,
                "Current / Channel": 0.80,
            },
            "note": "Extended point/drift area; responds to wind and water movement.",
        },
    ]

    results = []
    for s in specs:
        dist_nm = round(max(0.2, radius_nm * s["dist_factor"]), 2)
        p_lat, p_lon = offset_coords_nm(center_lat, center_lon, dist_nm, s["bearing"])

        score = 65
        if wind_mph >= 15.0 and "Leeward" in s["zone_type"]:
            score += 24
        elif wind_mph < 12.0 and (
            "Breakline" in s["zone_type"] or "Point" in s["zone_type"]
        ):
            score += 18

        if (
            water_flow in ("Rising / Incoming", "Falling / Outgoing")
            and "Flow" in s["zone_type"]
        ):
            score += 22
        elif water_flow == "Steady / Slack" and "Near-Shore" in s["zone_type"]:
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


def build_local_heatmap(
    layer_name: str,
    center_lat: float,
    center_lon: float,
    radius_nm: float,
    wind_mph: float,
    wind_dir: float,
    water_flow: str,
) -> list[list[float]]:
    flow_boost = 1.2 if water_flow != "Steady / Slack" else 0.9
    wind_boost = 1.2 if wind_mph >= 14.0 else 1.0

    if layer_name == "Inshore / Shallow":
        bearings = [
            (wind_dir + 180.0) % 360.0,
            (wind_dir + 145.0) % 360.0,
            (wind_dir + 215.0) % 360.0,
            wind_dir,
        ]
        weights = [0.95 * wind_boost, 0.80 * wind_boost, 0.75 * wind_boost, 0.65]
    elif layer_name == "Edge / Drop-Off":
        bearings = [
            (wind_dir + 90.0) % 360.0,
            (wind_dir + 270.0) % 360.0,
            (wind_dir + 45.0) % 360.0,
            (wind_dir + 135.0) % 360.0,
        ]
        weights = [0.92, 0.85, 0.78, 0.70]
    elif layer_name == "Current / Channel":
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
        d_nm = max(0.15, radius_nm * (0.25 + 0.16 * idx))
        p_lat, p_lon = offset_coords_nm(center_lat, center_lon, d_nm, brng)
        pts.append([p_lat, p_lon, min(1.0, round(w, 3))])
    return pts


def evaluate_local_presence(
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
    present = combined >= 55

    return {
        "present": present,
        "confidence": combined,
        "status": f"Favorable Match ({combined}%)"
        if present
        else f"Lower Match ({combined}%)",
        "reason": (
            f"Best local zone around your active coordinates is {top_spot['zone_type']} "
            f"({top_spot['dist_nm']} NM away, {top_spot['lat']:.4f}, {top_spot['lon']:.4f}) "
            f"with {wind_mph:.1f} mph wind, {temp_f:.1f}°F, and {water_flow.lower()}."
        ),
    }


def build_map(
    center_lat: float,
    center_lon: float,
    zoom: int,
    hide_overlays: bool,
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
        tooltip=f"Current Location ({loc_source})",
        popup=folium.Popup(
            f"<b>Current Location ({loc_source})</b><br>"
            f"Coords: {center_lat:.4f}, {center_lon:.4f}<br>"
            f"Wind: {wind_mph:.1f} mph @ {wind_dir:.0f}°",
            max_width=250,
        ),
        icon=folium.Icon(
            color="gray" if hide_overlays else ("blue" if presence_info["present"] else "orange"),
            icon="crosshairs",
            prefix="fa",
        ),
    ).add_to(fishing_map)

    if hide_overlays:
        return fishing_map

    gradients = {
        "Inshore / Shallow": {0.2: "blue", 0.5: "lime", 0.8: "orange", 1.0: "red"},
        "Edge / Drop-Off": {0.2: "cyan", 0.5: "teal", 0.8: "yellow", 1.0: "magenta"},
        "Current / Channel": {0.2: "lightblue", 0.5: "green", 0.8: "gold", 1.0: "darkred"},
        "Bait & Current Zones": {0.2: "purple", 0.5: "blue", 0.8: "cyan", 1.0: "yellow"},
        "General Fish Activity": {0.2: "navy", 0.5: "green", 0.8: "orange", 1.0: "red"},
    }

    for layer in selected_heatmaps:
        heat_data = build_local_heatmap(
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

    with st.sidebar:
        st.header("Area & Condition Controls")
        use_device_gps = st.checkbox("Use Device GPS Location", value=True)

        gps_lat = None
        gps_lon = None
        loc_source = "Manual / Default"

        if use_device_gps:
            geo = get_geolocation()
            if geo and "coords" in geo:
                gps_lat = float(geo["coords"]["latitude"])
                gps_lon = float(geo["coords"]["longitude"])
                loc_source = "Device GPS"

        lat = st.number_input(
            "Latitude",
            value=gps_lat if gps_lat is not None else LUBBOCK_LAT,
            format="%.4f",
            step=0.0050,
        )
        lon = st.number_input(
            "Longitude",
            value=gps_lon if gps_lon is not None else LUBBOCK_LON,
            format="%.4f",
            step=0.0050,
        )

        radius_nm = st.slider(
            "Scan Radius (NM)",
            min_value=0.5,
            max_value=15.0,
            value=3.0,
            step=0.5,
        )

        fish_group = st.selectbox(
            "Target Fish / Habitat Type",
            options=["Inshore / Shallow", "Edge / Drop-Off", "Current / Channel"],
            index=0,
        )

        selected_heatmaps = st.multiselect(
            "Heat Map Layers",
            options=[
                "Inshore / Shallow",
                "Edge / Drop-Off",
                "Current / Channel",
                "Bait & Current Zones",
                "General Fish Activity",
            ],
            default=["Inshore / Shallow", "Edge / Drop-Off", "Bait & Current Zones"],
        )

        water_flow = st.selectbox(
            "Water / Tide Movement",
            options=["Rising / Incoming", "Falling / Outgoing", "Steady / Slack"],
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
        zoom = st.slider("Map Zoom", min_value=8, max_value=15, value=12)
        show_condition_points = st.checkbox("Show Condition Coordinates", value=True)
        show_markers = st.checkbox("Show Spot Markers", value=True)

    hide_overlays, location_msg = is_in_lubbock_or_inland(lat, lon)

    candidates = generate_local_candidates(
        center_lat=lat,
        center_lon=lon,
        radius_nm=radius_nm,
        wind_mph=wind_mph,
        wind_dir=wind_dir,
        water_flow=water_flow,
    )
    presence_info = evaluate_local_presence(
        fish_group=fish_group,
        candidates=candidates,
        wind_mph=wind_mph,
        water_flow=water_flow,
        temp_f=fetched["temperature"],
    )

    if hide_overlays:
        st.warning(location_msg)
    elif presence_info["present"]:
        st.success(
            f"**{fish_group} Local Assessment:** {presence_info['status']} — {presence_info['reason']}"
        )
    else:
        st.info(
            f"**{fish_group} Local Assessment:** {presence_info['status']} — {presence_info['reason']}"
        )

    st.caption(
        f"Active Area: {loc_source} ({lat:.4f}, {lon:.4f}) | "
        f"Air Temp: {fetched['temperature']:.1f}°F | Wind: {wind_mph:.1f} mph @ {wind_dir:.0f}° | Flow: {water_flow}"
    )

    fishing_map = build_map(
        center_lat=lat,
        center_lon=lon,
        zoom=zoom,
        hide_overlays=hide_overlays,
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

    st_folium(fishing_map, width="100%", height=560, returned_objects=[])

    if not hide_overlays and show_condition_points and candidates:
        with st.expander("Condition-Driven Coordinates Around Active Area (Lat / Lon)"):
            for idx, pt in enumerate(candidates, start=1):
                st.write(
                    f"**#{idx} — {pt['zone_type']}** | Score: **{pt['score']}/100** | "
                    f"Coords: `{pt['lat']:.4f}, {pt['lon']:.4f}` ({pt['dist_nm']} NM) — {pt['note']}"
                )


if __name__ == "__main__":
    main()
