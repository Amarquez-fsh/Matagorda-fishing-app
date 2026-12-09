from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any


@dataclass
class SpeciesProfile:
    common_name: str
    scientific_name: str
    zone: str  # Inshore | Nearshore | Offshore & Pelagic | Freshwater
    geographic_range: str
    preferred_temp_f: tuple[float, float]
    typical_depth_ft: tuple[float, float]
    preferred_structures: list[str]
    key_forage: list[str]
    lure_profiles: dict[str, dict[str, str]]


SPECIES_DB: dict[str, SpeciesProfile] = {
    "Redfish / Red Drum": SpeciesProfile(
        common_name="Redfish / Red Drum",
        scientific_name="Sciaenops ocellatus",
        zone="Inshore",
        geographic_range="Atlantic coast (MA to FL) and Gulf of Mexico estuaries, bays, and passes",
        preferred_temp_f=(60.0, 82.0),
        typical_depth_ft=(1.0, 12.0),
        preferred_structures=["Seagrass beds", "Oyster beds", "Sandbars", "Tidal creeks", "Passes", "Shoreline transitions"],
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
    "Spotted Seatrout": SpeciesProfile(
        common_name="Spotted Seatrout",
        scientific_name="Cynoscion nebulosus",
        zone="Inshore",
        geographic_range="Mid-Atlantic to Gulf of Mexico bays, grass flats, channels, and passes",
        preferred_temp_f=(62.0, 82.0),
        typical_depth_ft=(2.0, 18.0),
        preferred_structures=["Seagrass beds", "Drop-offs", "Channels", "Oyster beds", "Current breaks", "Eddies"],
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
    "Snook": SpeciesProfile(
        common_name="Snook",
        scientific_name="Centropomus undecimalis",
        zone="Inshore",
        geographic_range="Peninsular Florida and Gulf/Atlantic warm-water passes, mangroves, and bridges",
        preferred_temp_f=(70.0, 86.0),
        typical_depth_ft=(2.0, 20.0),
        preferred_structures=["Mangroves", "Passes", "Inlets", "Bridge pilings", "Current breaks", "Eddies"],
        key_forage=["Glass minnows", "Pilchards", "Shrimp", "Mullet", "Small reef fish"],
        lure_profiles={
            "clear_water": {
                "lure": "Fluke-style soft jerkbait or topwater walk-the-dog plug",
                "color": "White/silver, bone, or natural pilchard/mullet",
                "size_weight": "3.5–5 in unweighted/lightly weighted swimhook or 1/8 oz head",
                "presentation": "Steady cadence into current eddies, shadow lines, and mangrove roots",
            },
            "stained_windy": {
                "lure": "Paddle-tail swimbait or bucktail/jig with scent",
                "color": "Chartreuse/white or bright gold/white",
                "size_weight": "3–4 in bait on 1/4–3/8 oz jighead",
                "presentation": "Work tightly along current seams and down-current sides of pilings",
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
        preferred_structures=["Drop-offs", "Channels", "Passes", "Jetties", "Mud flats", "Sandbars"],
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
        preferred_structures=["Passes", "Inlets", "Current breaks", "Artificial reefs", "Sandbars", "Piers"],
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
    "Red Snapper": SpeciesProfile(
        common_name="Red Snapper",
        scientific_name="Lutjanus campechanus",
        zone="Nearshore",
        geographic_range="Gulf of Mexico and South Atlantic reefs, wrecks, ledges, and offshore structures",
        preferred_temp_f=(65.0, 82.0),
        typical_depth_ft=(40.0, 250.0),
        preferred_structures=["Artificial reefs", "Natural reefs", "Wrecks", "Offshore platforms", "Underwater ledges"],
        key_forage=["Small reef fish", "Squid", "Crabs", "Shrimp", "Threadfin herring"],
        lure_profiles={
            "clear_water": {
                "lure": "Vertical jig, butterfly jig, or cut/whole bait on knocker/dropper rig",
                "color": "Pink, red, silver, or natural baitfish",
                "size_weight": "2–6 oz jig or sinker scaled to depth and current",
                "presentation": "Drop to structure/bottom and work vertically through the lower-to-mid water column",
            },
            "stained_windy": {
                "lure": "Heavy vertical jig or scented/baited bottom rig",
                "color": "Chartreuse, glow, or hot pink/red",
                "size_weight": "4–8 oz weight/jig to hold vertical angle in current",
                "presentation": "Controlled vertical lifts just above reef relief and ledges",
            },
        },
    ),
    "Mahi-Mahi": SpeciesProfile(
        common_name="Mahi-Mahi",
        scientific_name="Coryphaena hippurus",
        zone="Offshore & Pelagic",
        geographic_range="Warm Atlantic, Gulf, and Pacific offshore waters, weedlines, and current edges",
        preferred_temp_f=(74.0, 86.0),
        typical_depth_ft=(0.0, 40.0),
        preferred_structures=["Ocean fronts", "Current convergence", "Weedlines/floating cover", "Continental shelf edges"],
        key_forage=["Ballyhoo", "Flying fish / small reef fish", "Squid", "Threadfin herring"],
        lure_profiles={
            "clear_water": {
                "lure": "Ballyhoo skirted lure, feather/jet, or pitching bucktail/swimbait",
                "color": "Blue/white, green/yellow, or pink/white",
                "size_weight": "1–2 oz rigged ballyhoo/lure; 1/2–1 oz pitching jig",
                "presentation": "Troll clean current seams/weedlines at 6–8 knots; pitch immediately to visible fish",
            },
            "stained_windy": {
                "lure": "High-visibility skirted troll lure or chugger",
                "color": "Chartreuse/green, hot pink, or bright yellow/orange",
                "size_weight": "1.5–3 oz lure",
                "presentation": "Work along distinct color/temperature edges and current rips",
            },
        },
    ),
    "Largemouth Bass": SpeciesProfile(
        common_name="Largemouth Bass",
        scientific_name="Micropterus salmoides",
        zone="Freshwater",
        geographic_range="U.S. lakes, reservoirs, rivers, and bayous",
        preferred_temp_f=(62.0, 78.0),
        typical_depth_ft=(1.5, 22.0),
        preferred_structures=["Drop-offs", "Shoreline transitions", "Current breaks", "Eddies", "Underwater ledges"],
        key_forage=["Glass minnows", "Threadfin herring", "Aquatic insects", "Crabs / crayfish"],
        lure_profiles={
            "clear_water": {
                "lure": "Finesse worm/swimbait on shaky head or drop-shot / walking topwater",
                "color": "Green pumpkin, natural shad, or bone",
                "size_weight": "1/8–1/4 oz finesse head",
                "presentation": "Slow, subtle bottom/structure contact or rhythmic walk early/late",
            },
            "stained_windy": {
                "lure": "Bladed jig (chatterbait), spinnerbait, or squarebill crankbait",
                "color": "Chartreuse/white, black/blue, or firetiger",
                "size_weight": "3/8–1/2 oz",
                "presentation": "Steady vibration deflected off cover and windblown banks",
            },
        },
    ),
}


def _normalize_deg(deg: float) -> float:
    return deg % 360.0


def _angular_diff(a: float, b: float) -> float:
    d = abs(_normalize_deg(a) - _normalize_deg(b)) % 360.0
    return 360.0 - d if d > 180.0 else d


def _bearing_to_cardinal(deg: float) -> str:
    dirs = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    return dirs[int((_normalize_deg(deg) + 22.5) // 45.0) % 8]


def evaluate_conditions_and_intelligence(
    *,
    species_name: str,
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
    tide_state: str = "Incoming / Rising",
    current_speed_kts: float | None = None,
    water_clarity_ft: float | None = None,
    salinity_psu: float | None = None,
    dissolved_o2_mgl: float | None = None,
    cloud_cover_pct: float | None = None,
    rain_24h_in: float | None = None,
    time_of_day_period: str = "Morning / Dawn Transition",
) -> dict[str, Any]:
    profile = SPECIES_DB.get(species_name, SPECIES_DB["Spotted Seatrout"])

    unavailable_fields: list[str] = []
    if water_temp_f is None:
        unavailable_fields.append("Water Temperature (SST / Subsurface)")
    if wind_speed_mph is None or wind_dir_deg is None:
        unavailable_fields.append("Wind Speed / Direction")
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

    # Tide & current influence (avoiding blanket "always better" assumptions)
    tide_lower = tide_state.lower()
    if "incoming" in tide_lower or "rising" in tide_lower:
        tide_bearing = downwind_deg
        tide_rationale = (
            f"Rising/incoming water pushes forage toward shallow edges, flats, and structure faces, "
            f"while {profile.common_name} use moving water along edges and passes to ambush bait."
        )
    elif "outgoing" in tide_lower or "falling" in tide_lower:
        tide_bearing = _normalize_deg(downwind_deg + 180.0)
        tide_rationale = (
            f"Falling/outgoing water pulls baitfish and shrimp off flats and back through passes, cuts, "
            f"and channel breaklines where {profile.common_name} stage on current seams."
        )
    elif "high" in tide_lower:
        tide_bearing = upwind_deg
        tide_rationale = (
            f"High tide maximizes water depth over flats, oyster bars, and structure margins; current slows, "
            f"so {profile.common_name} spread along edges and shaded cover rather than tight current rips."
        )
    else:
        tide_bearing = _normalize_deg(downwind_deg + 90.0)
        tide_rationale = (
            f"Low/slack tide concentrates fish into deeper pockets, channels, and cuts; slower flow makes "
            f"subtle presentations and accurate structure placement critical."
        )

    # Combined movement heading
    w_weight = 0.65 if profile.zone == "Inshore" else 0.35
    f_weight = 1.0 - w_weight
    wind_factor = min(1.0, w_spd / 20.0)
    vx = w_weight * math.sin(math.radians(downwind_deg)) * wind_factor + f_weight * math.sin(math.radians(tide_bearing)) * 0.7
    vy = w_weight * math.cos(math.radians(downwind_deg)) * wind_factor + f_weight * math.cos(math.radians(tide_bearing)) * 0.7
    heading_deg = _normalize_deg(math.degrees(math.atan2(vx, vy))) if math.hypot(vx, vy) > 1e-4 else downwind_deg

    # Depth & light adjustment
    low_ft, high_ft = profile.typical_depth_ft
    mid_ft = (low_ft + high_ft) / 2.0
    bright_high_sun = (cloud_cover_pct is not None and cloud_cover_pct < 30.0) and ("Midday" in time_of_day_period or "Day" in time_of_day_period)
    if water_temp_f is not None:
        if water_temp_f > profile.preferred_temp_f[1]:
            holding_depth_ft = round(min(high_ft, mid_ft + (high_ft - low_ft) * 0.35), 1)
            temp_note = f"Water temp ({water_temp_f:.1f}°F) is above {profile.common_name}'s preferred {profile.preferred_temp_f[0]}–{profile.preferred_temp_f[1]}°F band, pushing fish deeper or into cooler/shaded water."
        elif water_temp_f < profile.preferred_temp_f[0]:
            holding_depth_ft = round(max(low_ft, mid_ft - (high_ft - low_ft) * 0.15 if w_spd < 10 else mid_ft + (high_ft - low_ft) * 0.25), 1)
            temp_note = f"Water temp ({water_temp_f:.1f}°F) is below preferred {profile.preferred_temp_f[0]}–{profile.preferred_temp_f[1]}°F; fish favor thermal stability and targeted feeding windows."
        else:
            holding_depth_ft = round(mid_ft if not bright_high_sun else min(high_ft, mid_ft + (high_ft - low_ft) * 0.25), 1)
            temp_note = f"Water temp ({water_temp_f:.1f}°F) sits inside preferred {profile.preferred_temp_f[0]}–{profile.preferred_temp_f[1]}°F range."
    else:
        holding_depth_ft = round(min(high_ft, mid_ft + (high_ft - low_ft) * 0.2) if bright_high_sun else mid_ft, 1)
        temp_note = "Water temperature unavailable; depth estimate uses structure profile and light conditions."

    # Barometer nuance (not assuming falling = always better)
    if baro_trend_3h_mb is not None and barometer_mb is not None:
        if baro_trend_3h_mb <= -2.0:
            baro_note = (
                f"Pressure is falling ({barometer_mb:.1f} mb, {baro_trend_3h_mb:+.1f} mb/3h). Pre-frontal activity can trigger "
                f"aggressive feeding if winds stay manageable, but approaching storms or sharp squalls can shut down shallow bites."
            )
        elif baro_trend_3h_mb >= 2.0:
            baro_note = (
                f"Pressure is rising ({barometer_mb:.1f} mb, {baro_trend_3h_mb:+.1f} mb/3h) behind a front. Expect clearer skies "
                f"and more cautious fish; downsize leaders/lures and focus on deeper edges or wind-sheltered pockets."
            )
        else:
            baro_note = f"Barometric pressure is steady ({barometer_mb:.1f} mb, {baro_trend_3h_mb:+.1f} mb/3h), supporting predictable movement patterns."
    else:
        baro_note = "Barometric pressure trend unavailable; evaluate alongside wind shift and cloud cover."

    # Clarity & lure selection
    is_stained = (water_clarity_ft is not None and water_clarity_ft < 3.0) or w_spd >= 14.0 or (rain_24h_in is not None and rain_24h_in >= 0.5)
    lure_choice = profile.lure_profiles["stained_windy" if is_stained else "clear_water"]

    primary_structure = profile.preferred_structures[0]
    secondary_structure = profile.preferred_structures[1] if len(profile.preferred_structures) > 1 else primary_structure
    transition_pair = f"{primary_structure} to {secondary_structure}"

    return {
        "species": profile.common_name,
        "scientific_name": profile.scientific_name,
        "zone": profile.zone,
        "coordinates": (lat, lon),
        "radius_nm": radius_nm,
        "projected_heading_deg": round(heading_deg),
        "projected_heading_cardinal": _bearing_to_cardinal(heading_deg),
        "holding_depth_ft": holding_depth_ft,
        "primary_structure": primary_structure,
        "transition_zone": transition_pair,
        "key_forage": profile.key_forage,
        "lure_recommendation": lure_choice,
        "explanations": {
            "where_and_heading": (
                f"Projected movement is toward {heading_deg:.0f}° ({_bearing_to_cardinal(heading_deg)}) within {radius_nm:.1f} NM of "
                f"({lat:.4f}, {lon:.4f}), driven by {w_spd:.1f} mph wind from {w_dir:.0f}° ({_bearing_to_cardinal(w_dir)}) "
                f"pushing surface drift toward {_bearing_to_cardinal(downwind_deg)} alongside {tide_state.lower()} flow."
            ),
            "depth_and_light": f"{temp_note} Light/period ({time_of_day_period}) places target depth near {holding_depth_ft} ft.",
            "structure_and_transitions": (
                f"Focus on {primary_structure} and {transition_pair} transitions where depth, current, or cover changes "
                f"concentrate ambush lanes."
            ),
            "tide_and_current": tide_rationale,
            "barometer_and_weather": baro_note,
            "forage_and_tackle": (
                f"Primary forage focus: {', '.join(profile.key_forage[:3])}. Recommended setup: {lure_choice['lure']} "
                f"({lure_choice['color']}, {lure_choice['size_weight']}) — {lure_choice['presentation']}."
            ),
            "day_progression": (
                f"As wind, light angle, and tide stage shift through the day, track edges aligning with "
                f"{_bearing_to_cardinal(downwind_deg)} drift and move toward deeper/sheltered transitions if sun intensifies "
                f"or current speeds up."
            ),
        },
        "unavailable_data": unavailable_fields,
    }
