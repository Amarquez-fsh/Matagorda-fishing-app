from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any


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
        key_forage=["Shrimp", "Glass minnows", "Pinfish", "Mullet", "Atlantic and Gulf anchovies"],
        lure_profiles={
            "clear_water": {
                "lure": "Slim soft-plastic jerkbait or suspending twitchbait",
                "color": "Silver/chartreuse, morning glory, or pearl/translucent",
                "size_weight": "3–4 in jerkbait on 1/8–1/4 oz light jighead",
                "presentation": "Crisp twitches with 1–2 second pauses over grass-sand transitions and potholes",
            },
            "stained_windy": {
                "lure": "Paddle-tail swimbait or live shrimp/croaker on slip/jig rig",
                "color": "Chartreuse, pink/chartreuse, or glow with chartreuse tail",
                "size_weight": "3.5–4 in bait on 1/4–3/8 oz jighead to hold bottom in chop/current",
                "presentation": "Controlled drift or slow-to-medium bottom tick along deeper edges and drop-offs",
            },
        },
    ),
    "Redfish / Red Drum": SpeciesProfile(
        common_name="Redfish / Red Drum",
        scientific_name="Sciaenops ocellatus",
        zone="Inshore",
        geographic_range="Atlantic coast (MA to FL) and Gulf of Mexico estuaries, bays, and passes",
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
                "color": "Natural baitfish / translucent rootbeer / hammered gold",
                "size_weight": "3–4 in soft plastic on 1/8–1/4 oz jighead; 1/4–1/2 oz spoon",
                "presentation": "Slow, steady roll along grass-to-sand edges or oyster margins",
            },
            "stained_windy": {
                "lure": "Thumping paddle-tail or live/cut shrimp under popping cork",
                "color": "Chartreuse/white, electric chicken, or bright red/chartreuse",
                "size_weight": "3.5–4 in paddle-tail on 1/4 oz jighead; 1/4 oz weighted hook",
                "presentation": "Moderate retrieve with short pauses along windward edges and current seams",
            },
        },
    ),
    "Flounder": SpeciesProfile(
        common_name="Flounder",
        scientific_name="Paralichthys lethostigma / albigutta",
        zone="Inshore",
        geographic_range="Atlantic and Gulf coastal bays, passes, jetties, and channel edges",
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
        key_forage=["Glass minnows", "Shrimp", "Small reef fish", "Atlantic and Gulf anchovies"],
        lure_profiles={
            "clear_water": {
                "lure": "4 in soft-plastic minnow/paddle-tail or live finger mullet/mud minnow",
                "color": "Natural shad, rootbeer/chartreuse, or glow/chartreuse",
                "size_weight": "1/4–1/2 oz jighead or Carolina rig with 1/2–1 oz sinker",
                "presentation": "Slow drag directly on the bottom across drop-offs and sand-to-mud transitions",
            },
            "stained_windy": {
                "lure": "4 in grub/swimbait tipped with strip bait or live minnow",
                "color": "Chartreuse, orange/chartreuse, or electric chicken",
                "size_weight": "3/8–3/4 oz jighead or Carolina rig matched to current speed",
                "presentation": "Methodical bottom contact with pauses so ambush predators can track",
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
        key_forage=["Atlantic and Gulf anchovies", "Glass minnows", "Pilchards", "Threadfin herring"],
        lure_profiles={
            "clear_water": {
                "lure": "Metal casting spoon, trolling spoon, or slender minnow lure",
                "color": "Silver, chrome/blue, or silver/pink",
                "size_weight": "1/2–1 oz casting spoon or trolling rig with short fluorocarbon/wire leader",
                "presentation": "Fast, continuous retrieve or trolling along bait rips and clean water edges",
            },
            "stained_windy": {
                "lure": "Crystal/metallic minnow plug or flashy spoon",
                "color": "Silver/chartreuse or bright pink/silver",
                "size_weight": "3/4–1 oz lure",
                "presentation": "Brisk retrieve near surface bait schools and current edges",
            },
        },
    ),
}


def _normalize_deg(deg: float) -> float:
    return deg % 360.0


def _bearing_to_cardinal(deg: float) -> str:
    dirs = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    return dirs[int((_normalize_deg(deg) + 22.5) // 45.0) % 8]


def evaluate_conditions_and_intelligence(
    *,
    species_name: str | None = None,
    species_key: str | None = None,
    lat: float,
    lon: float,
    radius_nm: float,
    water_temp_f: float | None = None,
    air_temp_f: float | None = None,
    wind_speed_mph: float | None = None,
    wind_dir_deg: float | None = None,
    wind_gust_mph: float | None = None,
    barometer_mb: float | None = None,
    baro_trend_3h_mb: float | None = None,
    tide_state: str = "Incoming",
    current_speed_kts: float | None = None,
    water_clarity_ft: float | None = None,
    salinity_psu: float | None = None,
    dissolved_o2_mgl: float | None = None,
    cloud_cover_pct: float | None = None,
    rain_24h_in: float | None = None,
    time_of_day_period: str = "Afternoon / Active Window",
) -> dict[str, Any]:
    chosen_key = species_name or species_key or "Spotted Seatrout"
    profile = SPECIES_DB.get(chosen_key, SPECIES_DB["Spotted Seatrout"])

    unavailable_fields: list[str] = []
    if water_temp_f is None:
        unavailable_fields.append("Water Temperature (SST / Subsurface)")
    if air_temp_f is None:
        unavailable_fields.append("Air Temperature")
    if wind_gust_mph is None:
        unavailable_fields.append("Wind Gusts")
    if barometer_mb is None or baro_trend_3h_mb is None:
        unavailable_fields.append("Barometric Pressure & Trend")
    if current_speed_kts is None:
        unavailable_fields.append("Current Velocity")
    if water_clarity_ft is None:
        unavailable_fields.append("Water Clarity / Turbidity")
    if salinity_psu is None:
        unavailable_fields.append("Salinity")
    if dissolved_o2_mgl is None:
        unavailable_fields.append("Dissolved Oxygen")
    if cloud_cover_pct is None:
        unavailable_fields.append("Cloud Cover")
    if rain_24h_in is None:
        unavailable_fields.append("24h Rainfall / Runoff")

    w_spd = wind_speed_mph if wind_speed_mph is not None else 10.0
    w_dir = wind_dir_deg if wind_dir_deg is not None else 135.0
    downwind_deg = _normalize_deg(w_dir + 180.0)
    upwind_deg = _normalize_deg(w_dir)

    tide_lower = (tide_state or "").lower()
    if "incoming" in tide_lower or "rising" in tide_lower:
        tide_bearing = downwind_deg
        tide_rationale = (
            f"Incoming/rising tide pushes bait toward edges, flats, and structure faces while "
            f"{profile.common_name} use moving water along transitions."
        )
    elif "outgoing" in tide_lower or "falling" in tide_lower:
        tide_bearing = _normalize_deg(downwind_deg + 180.0)
        tide_rationale = (
            f"Outgoing/falling tide pulls forage off flats and through passes, cuts, and channel seams "
            f"where {profile.common_name} ambush moving prey."
        )
    elif "high" in tide_lower:
        tide_bearing = upwind_deg
        tide_rationale = (
            f"High tide gives {profile.common_name} access over shallow bars and structure edges with "
            f"slower current speed."
        )
    else:
        tide_bearing = _normalize_deg(downwind_deg + 90.0)
        tide_rationale = (
            f"Low/slack tide concentrates fish into deeper pockets, cuts, and channel edges where flow "
            f"is reduced."
        )

    w_weight = 0.65 if profile.zone == "Inshore" else 0.40
    f_weight = 1.0 - w_weight
    wind_factor = min(1.0, w_spd / 20.0)
    vx = w_weight * math.sin(math.radians(downwind_deg)) * wind_factor + f_weight * math.sin(math.radians(tide_bearing)) * 0.7
    vy = w_weight * math.cos(math.radians(downwind_deg)) * wind_factor + f_weight * math.cos(math.radians(tide_bearing)) * 0.7
    heading_deg = _normalize_deg(math.degrees(math.atan2(vx, vy))) if math.hypot(vx, vy) > 1e-4 else downwind_deg

    low_ft, high_ft = profile.typical_depth_ft
    mid_ft = round((low_ft + high_ft) / 2.0, 1)
    is_stained = w_spd >= 14.0 or (water_clarity_ft is not None and water_clarity_ft < 3.0)
    lure_choice = profile.lure_profiles["stained_windy" if is_stained else "clear_water"]

    return {
        "species": profile.common_name,
        "scientific_name": profile.scientific_name,
        "zone": profile.zone,
        "coordinates": (lat, lon),
        "radius_nm": radius_nm,
        "projected_heading_deg": round(heading_deg),
        "projected_heading_cardinal": _bearing_to_cardinal(heading_deg),
        "holding_depth_ft": mid_ft,
        "primary_structure": profile.preferred_structures[0],
        "transition_zone": f"{profile.preferred_structures[0]} to {profile.preferred_structures[1]}",
        "key_forage": profile.key_forage,
        "lure_recommendation": lure_choice,
        "explanations": {
            "where_and_heading": (
                f"Projected heading is {heading_deg:.0f}° ({_bearing_to_cardinal(heading_deg)}) within "
                f"{radius_nm:.1f} NM of ({lat:.4f}, {lon:.4f}), shaped by {w_spd:.1f} mph wind from "
                f"{w_dir:.0f}° ({_bearing_to_cardinal(w_dir)}) and {tide_state.lower()} tide."
            ),
            "tide_and_current": tide_rationale,
            "structure_and_transitions": (
                f"Target {profile.preferred_structures[0]} and {profile.preferred_structures[0]} to "
                f"{profile.preferred_structures[1]} transitions around {mid_ft} ft."
            ),
            "forage_and_tackle": (
                f"Forage: {', '.join(profile.key_forage[:3])}. Use {lure_choice['lure']} "
                f"({lure_choice['color']}, {lure_choice['size_weight']}) — {lure_choice['presentation']}."
            ),
        },
        "unavailable_data": unavailable_fields,
    }
