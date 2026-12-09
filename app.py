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
        return (
            True,
            "Freshwater / Inland",
            f"Freshwater intelligence active near ({lat:.4f}, {lon:.4f}).",
        )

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
        z_type = (
            "Offshore / Pelagic"
            if (found_wave >= 1.2 or lat < 27.65)
            else "Bay / Inshore"
        )
        return (
            True,
            z_type,
            f"Saltwater {z_type.lower()} zone near ({lat:.4f}, {lon:.4f}) — wave height {found_wave:.1f} m.",
        )

    if (25.5 <= lat <= 29.8) and (-97.6 <= lon <= -93.8):
        dist_houston = _calc_nm(lat, lon, 29.7604, -95.3698)
        if dist_houston < 25.0 and lat > 29.62:
            return (
                False,
                "Inland / Non-Saltwater",
                f"Inland city area near ({lat:.4f}, {lon:.4f}) — saltwater heat map hidden.",
            )
        return (
            True,
            "Bay / Inshore",
            f"Gulf coastal/bay zone near ({lat:.4f}, {lon:.4f}).",
        )

    return (
        False,
        "Inland / Non-Saltwater",
        f"No saltwater habitat detected at ({lat:.4f}, {lon:.4f}) — saltwater heat map hidden.",
    )


def _fmt_or_unavail(val: float | None, unit: str, fmt: str = ".1f") -> str:
    if val is None:
        return "Unavailable (no sensor)"
    return f"{format(val, fmt)} {unit}".strip()


def _generate_all_candidate_spots(
    *,
    profile: SpeciesProfile,
    center_lat: float,
    center_lon: float,
    radius_nm: float,
    zone_type: str,
    air_temp_f: float,
    wind_mph: float,
    gusts_mph: float,
    wind_dir: float,
    cloud_pct: float,
    precip_in: float,
    pressure_hpa: float,
    tide_state: str,
    tide_cycle: str,
    moon_phase: str,
    light_window: str,
    clarity_level: str,
) -> list[dict[str, Any]]:
    """Generates many small condition-scored candidate spots across bearings and distance rings."""
    downwind = _norm_deg(wind_dir + 180.0)
    bearings_12 = [i * 30.0 for i in range(12)]
    rings = [0.22, 0.45, 0.70, 0.92]

    low_ft, high_ft = profile.typical_depth_ft
    base_depth = (low_ft + high_ft) / 2.0
    temp_low, temp_high = profile.preferred_temp_f
    temp_ok = temp_low <= air_temp_f <= temp_high

    spots: list[dict[str, Any]] = []
    for r_idx, r_frac in enumerate(rings):
        dist_nm = round(max(0.15, radius_nm * r_frac), 2)
        for b_idx, brng in enumerate(bearings_12):
            p_lat, p_lon = _offset_nm(center_lat, center_lon, dist_nm, brng)
            struct_name = profile.structures[
                (r_idx + b_idx) % len(profile.structures)
            ]

            ang_diff_downwind = abs(((brng - downwind + 180.0) % 360.0) - 180.0)
            ang_diff_wind = abs(((brng - wind_dir + 180.0) % 360.0) - 180.0)

            score = 62
            if temp_ok:
                score += 8
            if wind_mph >= 14.0 and ang_diff_downwind <= 45.0:
                score += 14
            elif wind_mph < 14.0 and ang_diff_wind <= 60.0:
                score += 10
            if tide_state in ("Incoming", "Outgoing") and struct_name in (
                "Channels",
                "Passes",
                "Current breaks",
                "Drop-offs",
                "Inlets",
            ):
                score += 11
            if tide_cycle == "Spring Tide" and tide_state != "Slack":
                score += 5
            if light_window in ("Dawn / Civil Twilight", "Dusk / Civil Twilight", "Night"):
                score += 5
            if precip_in > 0.25:
                score -= 6
            if gusts_mph - wind_mph >= 10.0 and ang_diff_downwind > 60.0:
                score -= 5

            score = max(25, min(98, score))
            est_depth = round(
                max(
                    low_ft,
                    min(
                        high_ft,
                        base_depth
                        + (r_idx - 1.5) * 1.6
                        + (1.5 if wind_mph >= 16.0 else 0.0)
                        - (1.2 if cloud_pct >= 70.0 else 0.0),
                    ),
                ),
                1,
            )

            spots.append(
                {
                    "lat": p_lat,
                    "lon": p_lon,
                    "dist_nm": dist_nm,
                    "bearing_deg": int(brng),
                    "cardinal": _cardinal(brng),
                    "structure": struct_name,
                    "depth_ft": est_depth,
                    "score": score,
                    "reason": (
                        f"{struct_name} ({_cardinal(brng)}, {dist_nm} NM, ~{est_depth} ft) | "
                        f"Wind {wind_mph:.1f} mph (gusts {gusts_mph:.1f}), {tide_state} ({tide_cycle}), "
                        f"{moon_phase}, {light_window}, {pressure_hpa:.0f} hPa."
                    ),
                }
            )

    return spots


def _build_species_heat_points(
    *,
    profile: SpeciesProfile,
    spots: list[dict[str, Any]],
    center_lat: float,
    center_lon: float,
) -> list[list[float]]:
    pts: list[list[float]] = [[round(center_lat, 5), round(center_lon, 5), 0.55]]
    for sp in spots:
        w = round(max(0.2, min(1.0, sp["score"] / 100.0)), 3)
        pts.append([sp["lat"], sp["lon"], w])
    return pts


def _summarize_species(
    *,
    profile: SpeciesProfile,
    spots: list[dict[str, Any]],
    zone_type: str,
    air_temp_f: float,
    wind_mph: float,
    gusts_mph: float,
    wind_dir: float,
    cloud_pct: float,
    precip_in: float,
    pressure_hpa: float,
    tide_state: str,
    tide_cycle: str,
    moon_phase: str,
    light_window: str,
    clarity_level: str,
    forecast_window: str,
) -> dict[str, Any]:
    ranked = sorted(spots, key=lambda x: x["score"], reverse=True)
    top = ranked[0]
    is_stained = clarity_level == "Stained / Choppy" or wind_mph >= 14.0
    tackle = profile.lure_stained if is_stained else profile.lure_clear

    temp_low, temp_high = profile.preferred_temp_f
    habitat_suitability = 88 if temp_low <= air_temp_f <= temp_high else 66
    feeding_activity = 70
    if tide_state in ("Incoming", "Outgoing"):
        feeding_activity += 13
    if tide_cycle == "Spring Tide":
        feeding_
