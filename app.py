from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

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

DEFAULT_LAT = 28.6943
DEFAULT_LON = -95.9681


@dataclass
class SpeciesProfile:
    common_name: str
    scientific_name: str
    zone: str
    geographic_range: str
    preferred_temp_f: tuple[float, float]
    typical_depth_ft: tuple[float, float]
    preferred_structures: list[str]
    key_forage: list[str]
    lure_profiles: dict[str, dict[str, str]]


SPECIES_DB: dict[str, SpeciesProfile] = {
    "Spotted Seatrout": SpeciesProfile(
        common_name="Spotted Seatrout",
        scientific_name="Cynoscion nebulosus",
        zone="Inshore",
        geographic_range="Mid-Atlantic to Gulf of Mexico bays, grass flats, channels, and passes",
        preferred_temp_f=(62.0, 82.0),
        typical_depth_ft=(2.0, 18.0),
        preferred_structures=[
            "Seagrass beds",
            "Drop-offs",
            "Channels",
            "Oyster beds",
            "Current breaks",
            "Eddies",
        ],
        key_forage=["Shrimp", "Glass minnows", "Pinfish", "Mullet", "Anchovies"],
        lure_profiles={
            "clear_water": {
                "lure": "Slim soft-plastic jerkbait or suspending twitchbait",
                "color": "Silver/chartreuse, morning glory, or pearl",
                "size_weight": "3-4 in on 1/8-1/4 oz jighead",
                "presentation": "Crisp twitches with 1-2 sec pauses over grass-sand edges",
            },
            "stained_windy": {
                "lure": "Paddle-tail swimbait or live shrimp under popping cork",
                "color": "Chartreuse, pink/chartreuse, or glow",
                "size_weight": "3.5-4 in on 1/4-3/8 oz jighead",
                "presentation": "Controlled drift or slow bottom tick along deeper edges",
            },
        },
    ),
    "Redfish / Red Drum": SpeciesProfile(
        common_name="Redfish / Red Drum",
        scientific_name="Sciaenops ocellatus",
        zone="Inshore",
        geographic_range="Atlantic and Gulf of Mexico estuaries, bays, flats, and passes",
        preferred_temp_f=(60.0, 82.0),
        typical_depth_ft=(1.0, 12.0),
        preferred_structures=[
            "Seagrass beds",
            "Oyster beds",
            "Sandbars",
            "Tidal creeks",
            "Passes",
            "Shoreline transitions",
        ],
        key_forage=["Shrimp", "Crabs", "Mullet", "Pinfish", "Glass minnows"],
        lure_profiles={
            "clear_water": {
                "lure": "Weedless paddle-tail swimbait or gold/copper spoon",
                "color": "Natural baitfish, rootbeer, or hammered gold",
                "size_weight": "3-4 in on 1/8-1/4 oz jighead; 1/4-1/2 oz spoon",
                "presentation": "Slow, steady roll along grass-to-sand or oyster edges",
            },
            "stained_windy": {
                "lure": "Thumping paddle-tail or shrimp under popping cork",
                "color": "Chartreuse/white, electric chicken, or red/chartreuse",
                "size_weight": "3.5-4 in on 1/4 oz jighead",
                "presentation": "Moderate retrieve with short pauses along current seams",
            },
        },
    ),
    "Flounder": SpeciesProfile(
        common_name="Flounder",
        scientific_name="Paralichthys lethostigma / albigutta",
        zone="Inshore",
        geographic_range="Atlantic and Gulf coastal bays, passes, jetties, and channels",
        preferred_temp_f=(58.0, 79.0),
        typical_depth_ft=(3.0, 35.0),
        preferred_structures=[
            "Drop-offs",
            "Channels",
            "Passes",
            "Jetties",
            "Mud flats",
            "Sandbars",
        ],
        key_forage=["Glass minnows", "Shrimp", "Small baitfish", "Anchovies"],
        lure_profiles={
            "clear_water": {
                "lure": "4 in soft-plastic minnow/paddle-tail or live finger mullet",
                "color": "Natural shad, rootbeer/chartreuse, or glow",
                "size_weight": "1/4-1/2 oz jighead or Carolina rig with 1/2-1 oz sinker",
                "presentation": "Slow drag on bottom across drop-offs and sand-mud transitions",
            },
            "stained_windy": {
                "lure": "4 in grub/swimbait tipped with strip bait or live minnow",
                "color": "Chartreuse, orange/chartreuse, or electric chicken",
                "size_weight": "3/8-3/4 oz jighead or Carolina rig",
                "presentation": "Methodical bottom contact with pauses in current flow",
            },
        },
    ),
    "Spanish Mackerel": SpeciesProfile(
        common_name="Spanish Mackerel",
        scientific_name="Scomberomorus maculatus",
        zone="Nearshore",
        geographic_range="Atlantic and Gulf nearshore waters, passes, beaches, and piers",
        preferred_temp_f=(68.0, 84.0),
        typical_depth_ft=(5.0, 45.0),
        preferred_structures=[
            "Passes",
            "Inlets",
            "Current breaks",
            "Artificial reefs",
            "Sandbars",
            "Piers",
        ],
        key_forage=["Anchovies", "Glass minnows", "Pilchards", "Threadfin herring"],
        lure_profiles={
            "clear_water": {
                "lure": "Metal casting spoon, trolling spoon, or slender minnow lure",
                "color": "Silver, chrome/blue, or silver/pink",
                "size_weight": "1/2-1 oz spoon with fluorocarbon/wire leader",
                "presentation": "Fast, continuous retrieve along bait rips and clean edges",
            },
            "stained_windy": {
                "lure": "Metallic minnow plug or flashy spoon",
                "color": "Silver/chartreuse or pink/silver",
                "size_weight": "3/4-1 oz lure",
                "presentation": "Brisk retrieve near surface bait and current edges",
            },
        },
    ),
}


def _normalize_deg(deg: float) -> float:
    return deg % 360.0


def _bearing_to_cardinal(deg: float) -> str:
    dirs = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    return dirs[int((_normalize_deg(deg) + 22.5) // 45.0) % 8]


def _calc_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, [lat1, lon1, lat2, lon2])
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    )
    c = 2 * math.asin(math.sqrt(a))
    return round(c * 3440.065, 1)


def _offset_nm(
    lat: float, lon: float, dist_nm: float, bearing_deg: float
) -> tuple[float, float]:
    lat_r = math.radians(lat)
    lon_r = math.radians(lon)
    brng_r = math.radians(bearing_deg)
    ang = dist_nm / 3440.065
    n_lat = math.asin(
        math.sin(lat_r) * math.cos(ang)
        + math.cos(lat_r) * math.sin(ang) * math.cos(brng_r)
    )
    n_lon = lon_r + math.atan2(
        math.sin(brng_r) * math.sin(ang) * math.cos(lat_r),
        math.cos(ang) - math.sin(lat_r) * math.sin(n_lat),
    )
    return round(math.degrees(n_lat), 5), round(math.degrees(n_lon), 5)


@st.cache_data(ttl=1800)
def _fetch_weather(lat: float, lon: float) -> dict[str, float]:
    fallback = {"temperature": 72.0, "windspeed": 10.0, "winddirection": 135.0}
    try:
        url = (
            f"https://api.open-meteo.com/v1/forecast"
            f"?latitude={lat:.4f}&longitude={lon:.4f}&current_weather=true"
        )
        r = requests.get(url, timeout=6)
        r.raise_for_status()
        cur = r.json().get("current_weather", {})
        return {
            "temperature": float(cur.get("temperature", fallback["temperature"])),
            "windspeed": float(cur.get("windspeed", fallback["windspeed"])),
            "winddirection": float(cur.get("winddirection", fallback["winddirection"])),
        }
    except Exception:
        return fallback


@st.cache_data(ttl=1800)
def _check_water_zone(lat: float, lon: float) -> tuple[bool, str, str]:
    pts = [
        (lat, lon),
        _offset_nm(lat, lon, 1.5, 90.0),
        _offset_nm(lat, lon, 1.5, 135.0),
        _offset_nm(lat, lon, 1.5, 180.0),
    ]
    latest_wave = None
    for s_lat, s_lon in pts:
        try:
            m_url = (
                f"https://marine-api.open-meteo.com/v1/marine"
                f"?latitude={s_lat:.4f}&longitude={s_lon:.4f}&current=wave_height"
            )
            m_r = requests.get(m_url, timeout=5)
            if m_r.status_code == 200:
                wh = m_r.json().get("current", {}).get("wave_height")
                if wh is not None:
                    latest_wave = float(wh)
                    break
        except Exception:
            continue

    if latest_wave is not None:
        zone = (
            "Offshore / Gulf"
            if (latest_wave >= 1.2 or lat < 27.65)
            else "Bay / Coastal"
        )
        return (
            True,
            zone,
            f"Fishable {zone.lower()} near ({lat:.4f}, {lon:.4f}) — wave height {latest_wave:.1f} m.",
        )

    if (25.5 <= lat <= 29.8) and (-97.6 <= lon <= -93.8):
        dist_houston = _calc_nm(lat, lon, 29.7604, -95.3698)
        if dist_houston < 25.0 and lat > 29.62:
            return (
                False,
                "Inland / Non-Fishable",
                f"Inland area near ({lat:.4f}, {lon:.4f}) — heat map hidden over land.",
            )
        return True, "Bay / Coastal", f"Coastal/bay zone near ({lat:.4f}, {lon:.4f})."

    return (
        False,
        "Inland / Non-Fishable",
        f"No fishable coastal/marine water at ({lat:.4f}, {lon:.4f}) — heat map hidden.",
    )


def evaluate_conditions_and_intelligence(
    *,
    species_key: str,
    lat: float,
    lon: float,
    radius_nm: float,
    air_temp_f: float,
    wind_speed_mph: float,
    wind_dir_deg: float,
    tide_state: str,
) -> dict[str, Any]:
    profile = SPECIES_DB.get(species_key, SPECIES_DB["Spotted Seatrout"])
    downwind_deg = _normalize_deg(wind_dir_deg + 180.0)
    upwind_deg = _normalize_deg(wind_dir_deg)
    tide_lower = tide_state.lower()

    if "incoming" in tide_lower:
        tide_bearing = downwind_deg
        tide_rationale = (
            f"Incoming tide pushes bait toward edges, flats, and structure faces while "
            f"{profile.common_name} use moving water along transitions."
        )
    elif "outgoing" in tide_lower:
        tide_bearing = _normalize_deg(downwind_deg + 180.0)
        tide_rationale = (
            f"Outgoing tide pulls forage off flats and through passes, cuts, and channel seams "
            f"where {profile.common_name} ambush moving prey."
        )
    else:
        tide_bearing = _normalize_deg(downwind_deg + 90.0)
        tide_rationale = (
            f"Slack tide concentrates {profile.common_name} into deeper pockets, cuts, and "
            f"channel edges where water movement stays active."
        )

    w_weight = 0.65 if profile.zone == "Inshore" else 0.40
    f_weight = 1.0 - w_weight
    wind_factor = min(1.0, wind_speed_mph / 20.0)
    vx = (
        w_weight * math.sin(math.radians(downwind_deg)) * wind_factor
        + f_weight * math.sin(math.radians(tide_bearing)) * 0.7
    )
    vy = (
        w_weight * math.cos(math.radians(downwind_deg)) * wind_factor
        + f_weight * math.cos(math.radians(tide_bearing)) * 0.7
    )
    heading_deg = (
        _normalize_deg(math.degrees(math.atan2(vx, vy)))
        if math.hypot(vx, vy) > 1e-4
        else downwind_deg
    )

    low_ft, high_ft = profile.typical_depth_ft
    mid_ft = round((low_ft + high_ft) / 2.0, 1)
    is_stained = wind_speed_mph >= 14.0
    lure_choice = profile.lure_profiles["stained_windy" if is_stained else "clear_water"]

    return {
        "species": profile.common_name,
        "projected_heading_deg": round(heading_deg),
        "projected_heading_cardinal": _bearing_to_cardinal(heading_deg),
        "holding_depth_ft": mid_ft,
        "transition_zone": f"{profile.preferred_structures[0]} to {profile.preferred_structures[1]}",
        "explanations": {
            "where_and_heading": (
                f"Projected heading is {heading_deg:.0f}° ({_bearing_to_cardinal(heading_deg)}) "
                f"within {radius_nm:.1f} NM of ({lat:.4f}, {lon:.4f}), shaped by "
                f"{wind_speed_mph:.1f} mph wind from {wind_dir_deg:.0f}° ({_bearing_to_cardinal(wind_dir_deg)}) "
                f"at {air_temp_f:.1f}°F and {tide_lower} tide."
            ),
            "tide_and_current": tide_rationale,
            "forage_and_tackle": (
                f"Forage: {', '.join(profile.key_forage[:3])}. Use {lure_choice['lure']} "
                f"({lure_choice['color']}, {lure_choice['size_weight']}) — {lure_choice['presentation']}."
            ),
        },
    }


def _heat_points(
    center_lat: float,
    center_lon: float,
    radius_nm: float,
    wind_mph: float,
    wind_dir: float,
    tide_state: str,
) -> list[list[float]]:
    flow_boost = 1.2 if tide_state != "Slack" else 0.9
    wind_boost = 1.2 if wind_mph >= 14.0 else 1.0
    bearings = [
        (wind_dir + 180.0) % 360.0,
        (wind_dir + 90.0) % 360.0,
        (wind_dir + 270.0) % 360.0,
        wind_dir,
    ]
    weights = [
        min(1.0, 0.95 * wind_boost),
        min(1.0, 0.88 * flow_boost),
        min(1.0, 0.84 * flow_boost),
        0.72,
    ]
    out = [[round(center_lat, 5), round(center_lon, 5), 0.65]]
    for idx, (brng, w) in enumerate(zip(bearings, weights), start=1):
        p_lat, p_lon = _offset_nm(
            center_lat, center_lon, max(0.15, radius_nm * (0.22 + 0.15 * idx)), brng
        )
        out.append([p_lat, p_lon, round(w, 3)])
    return out


def _spot_points(
    center_lat: float,
    center_lon: float,
    zone_type: str,
    radius_nm: float,
    wind_mph: float,
    wind_dir: float,
    tide_state: str,
) -> list[dict[str, Any]]:
    leeward = (wind_dir + 180.0) % 360.0
    specs = [
        (leeward, 0.42, "Leeward / Protected Edge", 90 if wind_mph >= 14 else 72),
        (
            (wind_dir + 90.0) % 360.0,
            0.50,
            "Channel / Depth Break",
            88 if tide_state != "Slack" else 70,
        ),
        (
            (wind_dir + 270.0) % 360.0,
            0.60,
            "Pass / Current Funnel",
            92 if tide_state != "Slack" else 65,
        ),
        (wind_dir, 0.55, "Windward / Bait Push", 84 if wind_mph >= 10 else 74),
    ]
    if zone_type == "Offshore / Gulf":
        specs = [
            (135.0, 0.55, "Current / Color Edge", 90),
            ((wind_dir + 90.0) % 360.0, 0.50, "Structure / Contour Line", 88),
            (wind_dir, 0.65, "Drift Line", 85),
            ((wind_dir + 270.0) % 360.0, 0.70, "Deep Drop / Rip", 82),
        ]
    rows: list[dict[str, Any]] = []
    for brng, fac, label, sc in specs:
        d_nm = round(max(0.2, radius_nm * fac), 2)
        p_lat, p_lon = _offset_nm(center_lat, center_lon, d_nm, brng)
        rows.append(
            {"lat": p_lat, "lon": p_lon, "dist_nm": d_nm, "label": label, "score": sc}
        )
    return sorted(rows, key=lambda x: x["score"], reverse=True)


def run_fishing_app() -> None:
    st.title("Tactical Fishing Map")

    if "map_lat" not in st.session_state:
        st.session_state.map_lat = DEFAULT_LAT
    if "map_lon" not in st.session_state:
        st.session_state.map_lon = DEFAULT_LON
    if "gps_done" not in st.session_state:
        st.session_state.gps_done = False

    with st.sidebar:
        st.header("Area & Condition Controls")
        use_gps = st.checkbox("Use Device GPS Location", value=False)
        if use_gps:
            geo = get_geolocation()
            if geo and "coords" in geo and not st.session_state.gps_done:
                st.session_state.map_lat = float(geo["coords"]["latitude"])
                st.session_state.map_lon = float(geo["coords"]["longitude"])
                st.session_state.gps_done = True
        else:
            st.session_state.gps_done = False

        lat_val = st.number_input(
            "Latitude",
            value=round(float(st.session_state.map_lat), 4),
            format="%.4f",
            step=0.0100,
        )
        lon_val = st.number_input(
            "Longitude",
            value=round(float(st.session_state.map_lon), 4),
            format="%.4f",
            step=0.0100,
        )
        if abs(lat_val - st.session_state.map_lat) > 1e-4 or abs(
            lon_val - st.session_state.map_lon
        ) > 1e-4:
            st.session_state.map_lat = lat_val
            st.session_state.map_lon = lon_val

        species_key = st.selectbox(
            "Target Species", options=list(SPECIES_DB.keys()), index=0
        )
        tide_state = st.selectbox(
            "Tide State", options=["Incoming", "Outgoing", "Slack"], index=0
        )
        radius_nm = st.slider(
            "Scan Radius (NM)", min_value=0.5, max_value=20.0, value=4.0, step=0.5
        )
        zoom = st.slider("Map Zoom", min_value=7, max_value=15, value=11)

        weather = _fetch_weather(st.session_state.map_lat, st.session_state.map_lon)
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

    c_lat = float(st.session_state.map_lat)
    c_lon = float(st.session_state.map_lon)
    has_water, zone_type, zone_msg = _check_water_zone(c_lat, c_lon)
    spots = _spot_points(
        c_lat, c_lon, zone_type, radius_nm, wind_mph, wind_dir, tide_state
    )

    if not has_water:
        st.warning(f"**No Fish Heat Map Shown:** {zone_msg}")
    else:
        st.success(f"**{species_key} — {zone_type}:** {zone_msg}")

    m = folium.Map(
        location=[c_lat, c_lon], zoom_start=zoom, tiles="OpenStreetMap", control_scale=True
    )
    folium.Marker(
        location=[c_lat, c_lon],
        tooltip=f"Viewed Area ({c_lat:.4f}, {c_lon:.4f})",
        icon=folium.Icon(
            color="blue" if has_water else "gray", icon="crosshairs", prefix="fa"
        ),
    ).add_to(m)

    if has_water:
        HeatMap(
            _heat_points(c_lat, c_lon, radius_nm, wind_mph, wind_dir, tide_state),
            name="Fish Activity Heat Map",
            radius=32,
            blur=24,
            min_opacity=0.4,
            max_zoom=16,
        ).add_to(m)
        for pt in spots:
            good = pt["score"] >= 80
            color = "#16a34a" if good else "#d97706"
            folium.CircleMarker(
                location=[pt["lat"], pt["lon"]],
                radius=9 if good else 7,
                color=color,
                fill=True,
                fill_color=color,
                fill_opacity=0.85,
                tooltip=f"{pt['label']} (Score {pt['score']})",
                popup=folium.Popup(
                    f"<b>{pt['label']}</b><br>Score: {pt['score']}/100<br>"
                    f"Coords: {pt['lat']:.4f}, {pt['lon']:.4f} ({pt['dist_nm']} NM)",
                    max_width=240,
                ),
            ).add_to(m)
        folium.LayerControl(collapsed=False).add_to(m)

    out = st_folium(
        m,
        key="fishing_map",
        width="100%",
        height=540,
        returned_objects=["center"],
    )
    if isinstance(out, dict) and isinstance(out.get("center"), dict):
        n_lat = float(out["center"].get("lat", c_lat))
        n_lon = float(out["center"].get("lng", c_lon))
        if _calc_nm(c_lat, c_lon, n_lat, n_lon) >= 0.25:
            st.session_state.map_lat = n_lat
            st.session_state.map_lon = n_lon

    if has_water:
        info = evaluate_conditions_and_intelligence(
            species_key=species_key,
            lat=c_lat,
            lon=c_lon,
            radius_nm=radius_nm,
            air_temp_f=weather["temperature"],
            wind_speed_mph=wind_mph,
            wind_dir_deg=wind_dir,
            tide_state=tide_state,
        )
        with st.expander("Conditions & Tackle Breakdown"):
            st.write(
                f"**Heading:** {info['projected_heading_deg']}° ({info['projected_heading_cardinal']}) | "
                f"**Depth:** {info['holding_depth_ft']} ft"
            )
            st.write(f"**Structure:** {info['transition_zone']}")
            st.write(
                f"**Notes:** {info['explanations']['where_and_heading']} "
                f"{info['explanations']['forage_and_tackle']}"
            )


if __name__ == "__main__":
    run_fishing_app()
