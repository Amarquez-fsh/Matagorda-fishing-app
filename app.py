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
    page_title="Saltwater & Freshwater Fishing Intelligence",
    layout="wide",
    initial_sidebar_state="expanded",
)

DEFAULT_LAT = 28.6689
DEFAULT_LON = -95.9431


@dataclass
class SpeciesProfile:
    common_name: str
    scientific_name: str
    category: str  # "Inshore", "Nearshore", "Offshore / Pelagic", "Freshwater"
    preferred_temp_f: tuple[float, float]
    typical_depth_ft: tuple[float, float]
    structures: list[str]
    forage: list[str]
    lure_clear: dict[str, str]
    lure_stained: dict[str, str]
    favor_incoming_tide: bool


SPECIES_DB: dict[str, SpeciesProfile] = {
    "Spotted Seatrout": SpeciesProfile(
        common_name="Spotted Seatrout",
        scientific_name="Cynoscion nebulosus",
        category="Inshore",
        preferred_temp_f=(62.0, 82.0),
        typical_depth_ft=(2.0, 18.0),
        structures=["Seagrass beds", "Drop-offs", "Channels", "Oyster beds", "Current breaks"],
        forage=["Shrimp", "Glass minnows", "Pinfish", "Mullet"],
        lure_clear={
            "bait_lure": "Slim soft-plastic jerkbait or suspending twitchbait",
            "color": "Silver/chartreuse, morning glory, or pearl",
            "size_weight": "3-4 in on 1/8-1/4 oz jighead",
            "presentation": "Crisp twitches with 1-2 sec pauses over grass-sand edges",
        },
        lure_stained={
            "bait_lure": "Paddle-tail swimbait or live shrimp under popping cork",
            "color": "Chartreuse, pink/chartreuse, or glow",
            "size_weight": "3.5-4 in on 1/4-3/8 oz jighead",
            "presentation": "Controlled drift or slow tick along deeper edges",
        },
        favor_incoming_tide=True,
    ),
    "Redfish / Red Drum": SpeciesProfile(
        common_name="Redfish / Red Drum",
        scientific_name="Sciaenops ocellatus",
        category="Inshore",
        preferred_temp_f=(60.0, 82.0),
        typical_depth_ft=(1.0, 12.0),
        structures=["Seagrass beds", "Oyster beds", "Sandbars", "Tidal creeks", "Passes"],
        forage=["Shrimp", "Crabs", "Mullet", "Pinfish"],
        lure_clear={
            "bait_lure": "Weedless paddle-tail swimbait or gold spoon",
            "color": "Natural baitfish, rootbeer, or gold",
            "size_weight": "3-4 in on 1/8-1/4 oz jighead; 1/4-1/2 oz spoon",
            "presentation": "Slow steady roll along grass-to-sand or oyster transitions",
        },
        lure_stained={
            "bait_lure": "Thumping paddle-tail or live/cut shrimp",
            "color": "Chartreuse/white, electric chicken, or red/chartreuse",
            "size_weight": "3.5-4 in on 1/4 oz jighead",
            "presentation": "Moderate retrieve with pauses along current seams and drains",
        },
        favor_incoming_tide=True,
    ),
    "Flounder": SpeciesProfile(
        common_name="Flounder",
        scientific_name="Paralichthys lethostigma / albigutta",
        category="Inshore",
        preferred_temp_f=(58.0, 79.0),
        typical_depth_ft=(3.0, 35.0),
        structures=["Drop-offs", "Channels", "Passes", "Jetties", "Mud flats"],
        forage=["Glass minnows", "Shrimp", "Small baitfish", "Anchovies"],
        lure_clear={
            "bait_lure": "4 in soft-plastic minnow/paddle-tail or live finger mullet",
            "color": "Natural shad, rootbeer/chartreuse, or glow",
            "size_weight": "1/4-1/2 oz jighead or Carolina rig (1/2-1 oz sinker)",
            "presentation": "Slow bottom drag across drop-offs and sand-mud transitions",
        },
        lure_stained={
            "bait_lure": "4 in grub/swimbait tipped with strip bait or live minnow",
            "color": "Chartreuse, orange/chartreuse, or electric chicken",
            "size_weight": "3/8-3/4 oz jighead or Carolina rig",
            "presentation": "Methodical bottom contact with pauses in outgoing/incoming flow",
        },
        favor_incoming_tide=False,
    ),
    "Snook": SpeciesProfile(
        common_name="Snook",
        scientific_name="Centropomus undecimalis",
        category="Inshore",
        preferred_temp_f=(68.0, 84.0),
        typical_depth_ft=(2.0, 20.0),
        structures=["Mangroves", "Passes", "Jetties", "Bridge pilings", "Current breaks"],
        forage=["Mullet", "Shrimp", "Pinfish", "Glass minnows"],
        lure_clear={
            "bait_lure": "Soft-plastic jerkbait, walking topwater, or live shrimp/mullet",
            "color": "White, pearl, or natural mullet",
            "size_weight": "3-4 in soft plastic on 1/8-1/4 oz jighead",
            "presentation": "Cast along current edges and shaded structure lines",
        },
        lure_stained={
            "bait_lure": "Paddle-tail swimbait or live pilchard/mullet",
            "color": "Chartreuse, white/chartreuse, or gold",
            "size_weight": "1/4-3/8 oz jighead",
            "presentation": "Steady retrieve tight to structure edges in moving water",
        },
        favor_incoming_tide=True,
    ),
    "Spanish Mackerel": SpeciesProfile(
        common_name="Spanish Mackerel",
        scientific_name="Scomberomorus maculatus",
        category="Nearshore",
        preferred_temp_f=(68.0, 84.0),
        typical_depth_ft=(5.0, 45.0),
        structures=["Passes", "Inlets", "Current breaks", "Artificial reefs", "Sandbars"],
        forage=["Anchovies", "Glass minnows", "Pilchards", "Threadfin herring"],
        lure_clear={
            "bait_lure": "Metal casting spoon, trolling spoon, or slender minnow lure",
            "color": "Silver, chrome/blue, or silver/pink",
            "size_weight": "1/2-1 oz spoon with fluorocarbon/wire leader",
            "presentation": "Fast continuous retrieve along bait rips and clean edges",
        },
        lure_stained={
            "bait_lure": "Flashy metal jig or silver/chartreuse minnow plug",
            "color": "Silver/chartreuse or pink/silver",
            "size_weight": "3/4-1 oz lure",
            "presentation": "Brisk retrieve near surface bait and current edges",
        },
        favor_incoming_tide=True,
    ),
    "King Mackerel": SpeciesProfile(
        common_name="King Mackerel",
        scientific_name="Scomberomorus cavalla",
        category="Nearshore",
        preferred_temp_f=(70.0, 84.0),
        typical_depth_ft=(15.0, 120.0),
        structures=["Artificial reefs", "Natural reefs", "Offshore platforms", "Ridges"],
        forage=["Menhaden", "Sardines", "Ballyhoo", "Threadfin herring"],
        lure_clear={
            "bait_lure": "Live pogie/menhaden, ribbonfish, or trolling spoon/duster",
            "color": "Silver, blue/silver, or pink/white",
            "size_weight": "1-2 oz weights / wire or heavy fluorocarbon leader",
            "presentation": "Slow-troll or drift live bait near structure edges and current",
        },
        lure_stained={
            "bait_lure": "High-flash spoon or cigar minnow/ballyhoo behind planers",
            "color": "Chartreuse/silver or pink/silver",
            "size_weight": "1.5-2.5 oz troll/drift rig",
            "presentation": "Steady troll or drift along temperature/current lines",
        },
        favor_incoming_tide=True,
    ),
    "Red Snapper": SpeciesProfile(
        common_name="Red Snapper",
        scientific_name="Lutjanus campechanus",
        category="Nearshore",
        preferred_temp_f=(64.0, 80.0),
        typical_depth_ft=(40.0, 220.0),
        structures=["Offshore platforms", "Artificial reefs", "Natural reefs", "Ridges"],
        forage=["Squid", "Small reef fish", "Crabs", "Anchovies"],
        lure_clear={
            "bait_lure": "Cut squid/menhaden or vertical jig / bucktail",
            "color": "Red, pink, or natural baitfish",
            "size_weight": "2-6 oz jig/sinker matched to current depth",
            "presentation": "Drop to bottom structure edge and work vertically off relief",
        },
        lure_stained={
            "bait_lure": "Cut bait on bottom rig or heavy vibrating jig",
            "color": "Chartreuse, red/white, or orange",
            "size_weight": "3-8 oz weight to hold bottom in current",
            "presentation": "Controlled bottom hold just up-current of structure",
        },
        favor_incoming_tide=False,
    ),
    "Mahi-Mahi": SpeciesProfile(
        common_name="Mahi-Mahi",
        scientific_name="Coryphaena hippurus",
        category="Offshore / Pelagic",
        preferred_temp_f=(74.0, 86.0),
        typical_depth_ft=(0.0, 60.0),
        structures=["Current breaks", "Ocean fronts", "Offshore platforms", "Eddies"],
        forage=["Ballyhoo", "Flying fish", "Squid", "Sardines"],
        lure_clear={
            "bait_lure": "Ballyhoo, trolling feather/skirt, or casting swimbait/popper",
            "color": "Blue/white, pink/white, or chartreuse/green",
            "size_weight": "1/2-2 oz trolling/casting rigs",
            "presentation": "Troll weedlines/current edges; pitch baits to surface fish",
        },
        lure_stained={
            "bait_lure": "Bright trolling skirt or chugger/popper",
            "color": "Chartreuse/pink or bright green/yellow",
            "size_weight": "1-2 oz rig",
            "presentation": "Active surface/near-surface pull along current seams",
        },
        favor_incoming_tide=True,
    ),
    "Largemouth Bass": SpeciesProfile(
        common_name="Largemouth Bass",
        scientific_name="Micropterus salmoides",
        category="Freshwater",
        preferred_temp_f=(62.0, 78.0),
        typical_depth_ft=(2.0, 16.0),
        structures=["Points", "Drop-offs", "Shoreline transitions", "Current breaks"],
        forage=["Glass minnows", "Threadfin herring", "Crabs", "Aquatic insects"],
        lure_clear={
            "bait_lure": "Soft-plastic worm, finesse swimbait, or suspending jerkbait",
            "color": "Green pumpkin, natural shad, or watermelon",
            "size_weight": "1/8-3/8 oz Texas/jig rig",
            "presentation": "Slowly work points, ledges, and cover edges with pauses",
        },
        lure_stained={
            "bait_lure": "Spinnerbait, chatterbait/bladed jig, or crankbait",
            "color": "Chartreuse/white, black/blue, or firetiger",
            "size_weight": "3/8-1/2 oz lure",
            "presentation": "Steady vibration and deflection along banks and depth breaks",
        },
        favor_incoming_tide=False,
    ),
}


def _norm_deg(deg: float) -> float:
    return deg % 360.0


def _cardinal(deg: float) -> str:
    dirs = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    return dirs[int((_norm_deg(deg) + 22.5) // 45.0) % 8]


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
def _fetch_weather_and_marine(lat: float, lon: float) -> dict[str, Any]:
    data: dict[str, Any] = {
        "air_temp_f": 72.0,
        "wind_speed_mph": 10.0,
        "wind_gusts_mph": None,
        "wind_dir_deg": 135.0,
        "cloud_cover_pct": None,
        "precip_in": None,
        "pressure_hpa": None,
        "humidity_pct": None,
        "wave_height_m": None,
        "swell_period_s": None,
        "ocean_current_kts": None,
        "water_temp_f": None,
        "salinity_psu": None,
    }
    try:
        w_url = (
            f"https://api.open-meteo.com/v1/forecast"
            f"?latitude={lat:.4f}&longitude={lon:.4f}"
            f"&current=temperature_2m,relative_humidity_2m,precipitation,cloud_cover,surface_pressure,wind_speed_10m,wind_direction_10m,wind_gusts_10m"
            f"&temperature_unit=fahrenheit&wind_speed_unit=mph&precipitation_unit=inch"
        )
        r = requests.get(w_url, timeout=6)
        r.raise_for_status()
        cur = r.json().get("current", {})
        if cur.get("temperature_2m") is not None:
            data["air_temp_f"] = float(cur["temperature_2m"])
        if cur.get("wind_speed_10m") is not None:
            data["wind_speed_mph"] = float(cur["wind_speed_10m"])
        if cur.get("wind_gusts_10m") is not None:
            data["wind_gusts_mph"] = float(cur["wind_gusts_10m"])
        if cur.get("wind_direction_10m") is not None:
            data["wind_dir_deg"] = float(cur["wind_direction_10m"])
        if cur.get("cloud_cover") is not None:
            data["cloud_cover_pct"] = float(cur["cloud_cover"])
        if cur.get("precipitation") is not None:
            data["precip_in"] = float(cur["precipitation"])
        if cur.get("surface_pressure") is not None:
            data["pressure_hpa"] = float(cur["surface_pressure"])
        if cur.get("relative_humidity_2m") is not None:
            data["humidity_pct"] = float(cur["relative_humidity_2m"])
    except Exception:
        pass

    try:
        m_url = (
            f"https://marine-api.open-meteo.com/v1/marine"
            f"?latitude={lat:.4f}&longitude={lon:.4f}"
            f"&current=wave_height,swell_wave_period,ocean_current_velocity"
        )
        mr = requests.get(m_url, timeout=6)
        if mr.status_code == 200:
            mcur = mr.json().get("current", {})
            if mcur.get("wave_height") is not None:
                data["wave_height_m"] = float(mcur["wave_height"])
            if mcur.get("swell_wave_period") is not None:
                data["swell_period_s"] = float(mcur["swell_wave_period"])
            if mcur.get("ocean_current_velocity") is not None:
                # Open-Meteo marine current velocity is in km/h; convert to knots
                data["ocean_current_kts"] = round(
                    float(mcur["ocean_current_velocity"]) * 0.539957, 2
                )
    except Exception:
        pass

    return data


@st.cache_data(ttl=1800)
def _check_zone_fishability(
    lat: float, lon: float, mode: str, wave_height_m: float | None
) -> tuple[bool, str, str]:
    if mode == "Freshwater Mode":
        return True, "Freshwater / Inland", f"Freshwater intelligence active near ({lat:.4f}, {lon:.4f})."

    # Check nearby coastal/marine sample points for wave data
    pts = [
        (lat, lon),
        _offset_nm(lat, lon, 1.5, 90.0),
        _offset_nm(lat, lon, 1.5, 135.0),
        _offset_nm(lat, lon, 1.5, 180.0),
    ]
    found_wave = wave_height_m
    if found_wave is None:
        for s_lat, s_lon in pts[1:]:
            try:
                m_url = (
                    f"https://marine-api.open-meteo.com/v1/marine"
                    f"?latitude={s_lat:.4f}&longitude={s_lon:.4f}&current=wave_height"
                )
                mr = requests.get(m_url, timeout=5)
                if mr.status_code == 200:
                    wh = mr.json().get("current", {}).get("wave_height")
                    if wh is not None:
                        found_wave = float(wh)
                        break
            except Exception:
                continue

    if found_wave is not None:
        z_type = "Offshore / Pelagic" if (found_wave >= 1.2 or lat < 27.65) else "Bay / Inshore"
        return True, z_type, f"Saltwater {z_type.lower()} zone near ({lat:.4f}, {lon:.4f}) — wave height {found_wave:.1f} m."

    if (25.5 <= lat <= 29.8) and (-97.6 <= lon <= -93.8):
        dist_houston = _calc_nm(lat, lon, 29.7604, -95.3698)
        if dist_houston < 25.0 and lat > 29.62:
            return False, "Inland / Non-Saltwater", f"Inland city area near ({lat:.4f}, {lon:.4f}) — saltwater heat map hidden."
        return True, "Bay / Inshore", f"Gulf coastal/bay zone near ({lat:.4f}, {lon:.4f})."

    return False, "Inland / Non-Saltwater", f"No saltwater habitat detected at ({lat:.4f}, {lon:.4f}) — saltwater heat map hidden."


def _fmt_or_unavail(val: float | None, unit: str, fmt: str = ".1f") -> str:
    if val is None:
        return "Unavailable (no live sensor)"
    return f"{format(val, fmt)} {unit}".strip()


def _build_species_heat_points(
    *,
    profile: SpeciesProfile,
    center_lat: float,
    center_lon: float,
    radius_nm: float,
    wind_mph: float,
    wind_dir: float,
    tide_state: str,
    clarity_level: str,
) -> list[list[float]]:
    downwind = _norm_deg(wind_dir + 180.0)
    cross_a = _norm_deg(wind_dir + 90.0)
    cross_b = _norm_deg(wind_dir + 270.0)
    tide_match = (
        (tide_state == "Incoming" and profile.favor_incoming_tide)
        or (tide_state == "Outgoing" and not profile.favor_incoming_tide)
    )
    tide_mult = 1.2 if tide_match else (1.05 if tide_state != "Slack" else 0.85)
    wind_mult = 1.18 if wind_mph >= 14.0 else 1.0
    clarity_mult = 1.1 if clarity_level == "Stained / Choppy" and wind_mph >= 12.0 else 1.0

    bearings = [downwind, cross_a, cross_b, wind_dir]
    base_w = [0.92, 0.84, 0.80, 0.68]
    pts: list[list[float]] = [[round(center_lat, 5), round(center_lon, 5), 0.60]]
    for idx, (brng, bw) in enumerate(zip(bearings, base_w), start=1):
        d_nm = round(max(0.2, radius_nm * (0.22 + 0.14 * idx)), 2)
        p_lat, p_lon = _offset_nm(center_lat, center_lon, d_nm, brng)
        w = min(1.0, round(bw * tide_mult * wind_mult * clarity_mult, 3))
        pts.append([p_lat, p_lon, w])
    return pts


def _evaluate_species_intelligence(
    *,
    profile: SpeciesProfile,
    lat: float,
    lon: float,
    radius_nm: float,
    zone_type: str,
    air_temp_f: float,
    wind_mph: float,
    wind_gusts: float | None,
    wind_dir: float,
    cloud_cover: float | None,
    precip_in: float | None,
    pressure_hpa: float | None,
    tide_state: str,
    clarity_level: str,
    period_label: str,
) -> dict[str, Any]:
    downwind = _norm_deg(wind_dir + 180.0)
    tide_bearing = downwind if tide_state == "Incoming" else (
        _norm_deg(downwind + 180.0) if tide_state == "Outgoing" else _norm_deg(downwind + 90.0)
    )

    w_weight = 0.65 if profile.category == "Inshore" else 0.42
    f_weight = 1.0 - w_weight
    wind_factor = min(1.0, wind_mph / 20.0)
    vx = w_weight * math.sin(math.radians(downwind)) * wind_factor + f_weight * math.sin(math.radians(tide_bearing)) * 0.7
    vy = w_weight * math.cos(math.radians(downwind)) * wind_factor + f_weight * math.cos(math.radians(tide_bearing)) * 0.7
    heading_deg = _norm_deg(math.degrees(math.atan2(vx, vy))) if math.hypot(vx, vy) > 1e-4 else downwind

    low_ft, high_ft = profile.typical_depth_ft
    depth_ft = round((low_ft + high_ft) / 2.0, 1)
    if wind_mph >= 16.0 and profile.category == "Inshore":
        depth_ft = round(min(high_ft, depth_ft + 2.0), 1)
    elif cloud_cover is not None and cloud_cover >= 70.0:
        depth_ft = round(max(low_ft, depth_ft - 1.5), 1)

    is_stained = clarity_level == "Stained / Choppy" or wind_mph >= 14.0
    tackle = profile.lure_stained if is_stained else profile.lure_clear

    # Multi-model suitability & activity scoring (distinct components)
    temp_low, temp_high = profile.preferred_temp_f
    habitat_suitability = 86 if temp_low <= air_temp_f <= temp_high else 66
    feeding_activity = 72
    if tide_state in ("Incoming", "Outgoing"):
        feeding_activity += 14
    if 6.0 <= wind_mph <= 18.0:
        feeding_activity += 8
    if precip_in is not None and precip_in > 0.25:
        feeding_activity -= 8
    feeding_activity = max(25, min(97, feeding_activity))

    spot_lat, spot_lon = _offset_nm(center_lat := lat, center_lon := lon, round(max(0.3, radius_nm * 0.45), 2), heading_deg)
    structure_focus = f"{profile.structures[0]} -> {profile.structures[1]}"

    gust_txt = f" (gusts {wind_gusts:.1f} mph)" if wind_gusts is not None else ""
    press_txt = f"{pressure_hpa:.0f} hPa" if pressure_hpa is not None else "Unavailable"

    return {
        "species": profile.common_name,
        "scientific_name": profile.scientific_name,
        "category": profile.category,
        "period": period_label,
        "spot_lat": spot_lat,
        "spot_lon": spot_lon,
        "heading_deg": round(heading_deg),
        "heading_cardinal": _cardinal(heading_deg),
        "depth_ft": depth_ft,
        "structure_focus": structure_focus,
        "habitat_suitability": habitat_suitability,
        "feeding_activity": feeding_activity,
        "forage_str": ", ".join(profile.forage[:3]),
        "tackle": tackle,
        "why_text": (
            f"[{period_label} | {zone_type}] Target heading {round(heading_deg)}° ({_cardinal(heading_deg)}) "
            f"near `{spot_lat:.4f}, {spot_lon:.4f}` around {depth_ft} ft along {structure_focus}. "
            f"Wind is {wind_mph:.1f} mph{gust_txt} from {round(wind_dir)}° ({_cardinal(wind_dir)}), "
            f"air temp {air_temp_f:.1f}°F, pressure {press_txt}, and {tide_state.lower()} tide."
        ),
    }


def main() -> None:
    st.title("Saltwater & Freshwater Fishing Intelligence")

    if "anchor_lat" not in st.session_state:
        st.session_state.anchor_lat = DEFAULT_LAT
    if "anchor_lon" not in st.session_state:
        st.session_state.anchor_lon = DEFAULT_LON
    if "gps_applied" not in st.session_state:
        st.session_state.gps_applied = False

    with st.sidebar:
        st.header("1. Location & Mode")
        water_mode = st.radio(
            "Fishing Mode",
            options=["Saltwater Priority", "Freshwater Mode"],
            index=0,
        )
        use_gps = st.checkbox("Use Device GPS Location", value=False)
        if use_gps:
            geo = get_geolocation()
            if geo and "coords" in geo and not st.session_state.gps_applied:
                st.session_state.anchor_lat = float(geo["coords"]["latitude"])
                st.session_state.anchor_lon = float(geo["coords"]["longitude"])
                st.session_state.gps_applied = True
        else:
            st.session_state.gps_applied = False

        with st.form("location_form"):
            in_lat = st.number_input(
                "Latitude", value=float(st.session_state.anchor_lat), format="%.4f", step=0.0100
            )
            in_lon = st.number_input(
                "Longitude", value=float(st.session_state.anchor_lon), format="%.4f", step=0.0100
            )
            if st.form_submit_button("Apply Coordinates"):
                st.session_state.anchor_lat = float(in_lat)
                st.session_state.anchor_lon = float(in_lon)

        st.header("2. Multi-Species Selection")
        available_species = [
            name
            for name, prof in SPECIES_DB.items()
            if (water_mode == "Freshwater Mode" and prof.category == "Freshwater")
            or (water_mode == "Saltwater Priority" and prof.category != "Freshwater")
        ]
        default_selection = (
            ["Spotted Seatrout", "Redfish / Red Drum"]
            if water_mode == "Saltwater Priority"
            else ["Largemouth Bass"]
        )
        selected_species = st.multiselect(
            "Select One or More Fish Types",
            options=available_species,
            default=[s for s in default_selection if s in available_species],
        )
        if not selected_species:
            selected_species = [available_species[0]]

        env = _fetch_weather_and_marine(
            st.session_state.anchor_lat, st.session_state.anchor_lon
        )

        st.header("3. Weather, Ocean, Tide & Light")
        wind_mph = st.slider(
            "Wind Speed (mph)",
            min_value=0.0,
            max_value=35.0,
            value=min(35.0, max(0.0, round(float(env["wind_speed_mph"]), 1))),
            step=0.5,
        )
        wind_dir = st.slider(
            "Wind Direction From (deg)",
            min_value=0.0,
            max_value=360.0,
            value=min(360.0, max(0.0, round(float(env["wind_dir_deg"]), 0))),
            step=5.0,
        )
        tide_state = st.selectbox(
            "Tide / Flow Stage",
            options=["Incoming", "Outgoing", "Slack"],
            index=0,
        )
        clarity_level = st.selectbox(
            "Water Clarity / Chop",
            options=["Clear / Moderate", "Stained / Choppy"],
            index=1 if wind_mph >= 14.0 else 0,
        )
        forecast_horizon = st.selectbox(
            "Forecast Window",
            options=["Current", "3-Hour", "6-Hour", "12-Hour", "Daily"],
            index=0,
        )
        radius_nm = st.slider(
            "Scan Radius (NM)", min_value=0.5, max_value=20.0, value=4.0, step=0.5
        )
        zoom = st.slider("Map Zoom", min_value=7, max_value=15, value=11)

        with st.expander("Sensor & Marine Data Quality"):
            st.caption(f"Air Temp (live): {env['air_temp_f']:.1f} °F")
            st.caption(f"Wind Gusts (live): {_fmt_or_unavail(env['wind_gusts_mph'], 'mph')}")
            st.caption(f"Barometric Pressure (live): {_fmt_or_unavail(env['pressure_hpa'], 'hPa', '.0f')}")
            st.caption(f"Cloud Cover (live): {_fmt_or_unavail(env['cloud_cover_pct'], '%', '.0f')}")
            st.caption(f"Wave Height (live marine): {_fmt_or_unavail(env['wave_height_m'], 'm')}")
            st.caption(f"Ocean Current (live marine): {_fmt_or_unavail(env['ocean_current_kts'], 'kts', '.2f')}")
            st.caption("Water Temp / Salinity / DO / Bathymetry: Unavailable (no live sensor)")

    c_lat = float(st.session_state.anchor_lat)
    c_lon = float(st.session_state.anchor_lon)
    has_water, zone_type, zone_msg = _check_zone_fishability(
        c_lat, c_lon, water_mode, env["wave_height_m"]
    )

    if not has_water:
        st.warning(f"**Heat Maps & Fish Spots Hidden:** {zone_msg}")
    else:
        st.success(f"**{zone_type} ({forecast_horizon}):** {zone_msg}")

    m = folium.Map(
        location=[c_lat, c_lon],
        zoom_start=zoom,
        tiles="OpenStreetMap",
        control_scale=True,
    )
    folium.Marker(
        location=[c_lat, c_lon],
        tooltip=f"Active Area ({c_lat:.4f}, {c_lon:.4f})",
        icon=folium.Icon(
            color="blue" if has_water else "gray", icon="crosshairs", prefix="fa"
        ),
    ).add_to(m)

    species_reports: list[dict[str, Any]] = []
    if has_water:
        palette = [
            {0.2: "blue", 0.5: "lime", 0.8: "orange", 1.0: "red"},
            {0.2: "cyan", 0.5: "teal", 0.8: "yellow", 1.0: "magenta"},
            {0.2: "lightblue", 0.5: "green", 0.8: "gold", 1.0: "darkred"},
        ]
        for idx, sp_name in enumerate(selected_species):
            prof = SPECIES_DB[sp_name]
            rep = _evaluate_species_intelligence(
                profile=prof,
                lat=c_lat,
                lon=c_lon,
                radius_nm=radius_nm,
                zone_type=zone_type,
                air_temp_f=float(env["air_temp_f"]),
                wind_mph=wind_mph,
                wind_gusts=env["wind_gusts_mph"],
                wind_dir=wind_dir,
                cloud_cover=env["cloud_cover_pct"],
                precip_in=env["precip_in"],
                pressure_hpa=env["pressure_hpa"],
                tide_state=tide_state,
                clarity_level=clarity_level,
                period_label=forecast_horizon,
            )
            species_reports.append(rep)

            heat_pts = _build_species_heat_points(
                profile=prof,
                center_lat=c_lat,
                center_lon=c_lon,
                radius_nm=radius_nm,
                wind_mph=wind_mph,
                wind_dir=wind_dir,
                tide_state=tide_state,
                clarity_level=clarity_level,
            )
            HeatMap(
                heat_pts,
                name=f"{sp_name} Heat Map",
                radius=32,
                blur=24,
                min_opacity=0.38,
                max_zoom=16,
                gradient=palette[idx % len(palette)],
            ).add_to(m)

            folium.CircleMarker(
                location=[rep["spot_lat"], rep["spot_lon"]],
                radius=9,
                color="#16a34a" if rep["feeding_activity"] >= 75 else "#d97706",
                fill=True,
                fill_color="#16a34a" if rep["feeding_activity"] >= 75 else "#d97706",
                fill_opacity=0.88,
                tooltip=f"{sp_name} | Activity {rep['feeding_activity']}%",
                popup=folium.Popup(
                    f"<b>{sp_name}</b><br>"
                    f"Suitability: {rep['habitat_suitability']}% | Activity: {rep['feeding_activity']}%<br>"
                    f"Depth: ~{rep['depth_ft']} ft | Structure: {rep['structure_focus']}<br>"
                    f"Coords: {rep['spot_lat']:.4f}, {rep['spot_lon']:.4f}",
                    max_width=260,
                ),
            ).add_to(m)

        folium.LayerControl(collapsed=False).add_to(m)

    st_folium(
        m,
        key="fishing_intelligence_map",
        width="100%",
        height=540,
        returned_objects=[],
    )

    if has_water and species_reports:
        with st.expander("Multi-Species Intelligence, Forage & Tackle Breakdown", expanded=True):
            for rep in species_reports:
                st.markdown(f"### {rep['species']} (*{rep['scientific_name']}*) — {rep['category']}")
                st.write(
                    f"**Habitat Suitability:** {rep['habitat_suitability']}% | "
                    f"**Feeding Activity:** {rep['feeding_activity']}% | "
                    f"**Target Depth:** ~{rep['depth_ft']} ft | "
                    f"**Structure:** {rep['structure_focus']}"
                )
                st.write(
                    f"**Forage:** {rep['forage_str']} | "
                    f"**Lure / Bait:** {rep['tackle']['bait_lure']} "
                    f"({rep['tackle']['color']}, {rep['tackle']['size_weight']}) — {rep['tackle']['presentation']}"
                )
                st.caption(rep["why_text"])


if __name__ == "__main__":
    main()
