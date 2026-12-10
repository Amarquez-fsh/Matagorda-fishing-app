from __future__ import annotations

import hashlib
import math
from typing import Any

from .geo import cardinal, norm_deg, offset_nm
from .models import SpeciesProfile
from .zones import zone_matches


def _unit_hash(seed_text: str) -> float:
    digest = hashlib.sha256(seed_text.encode("utf-8")).digest()
    val = int.from_bytes(digest[:8], "big")
    return val / float(2**64)


def generate_all_candidate_spots(
    *,
    profile: SpeciesProfile,
    center_lat: float,
    center_lon: float,
    radius_nm: float,
    zone_type: str,
    temp_f: float | None,
    wind_mph: float | None,
    gusts_mph: float | None,
    wind_dir: float | None,
    cloud_pct: float | None,
    precip_in: float | None,
    pressure_hpa: float | None,
    tide_state: str,
    tide_cycle: str,
    moon_phase: str,
    light_window: str,
    num_spots: int = 80,
) -> list[dict[str, Any]]:
    wind_known = wind_mph is not None and wind_dir is not None
    downwind = norm_deg(wind_dir + 180.0) if wind_known else 0.0

    low_ft, high_ft = profile.typical_depth_ft
    base_depth = (low_ft + high_ft) / 2.0
    temp_low, temp_high = profile.preferred_temp_f
    temp_ok = temp_f is not None and temp_low <= temp_f <= temp_high
    zone_ok = zone_matches(profile, zone_type)
    tide_txt = (
        "no tide (freshwater)" if tide_state == "N/A" else f"{tide_state} tide ({tide_cycle})"
    )

    num_clusters = 6
    clusters: list[tuple[float, float]] = []
    for c_idx in range(num_clusters):
        c_ang = _unit_hash(f"{center_lat:.4f}:{center_lon:.4f}:c_ang:{c_idx}") * 360.0
        c_dist = radius_nm * (
            0.18 + 0.68 * math.sqrt(_unit_hash(f"{center_lat:.4f}:{center_lon:.4f}:c_dist:{c_idx}"))
        )
        c_lat, c_lon = offset_nm(center_lat, center_lon, c_dist, c_ang)
        clusters.append((c_lat, c_lon))

    spots: list[dict[str, Any]] = []
    for idx in range(max(25, num_spots)):
        if idx < num_clusters * 7:
            c_lat, c_lon = clusters[idx % num_clusters]
            sub_ang = _unit_hash(f"{center_lat:.4f}:{center_lon:.4f}:s_ang:{idx}") * 360.0
            sub_dist = max(
                0.08,
                radius_nm * (0.04 + 0.22 * _unit_hash(f"{center_lat:.4f}:{center_lon:.4f}:s_dist:{idx}")),
            )
            p_lat, p_lon = offset_nm(c_lat, c_lon, sub_dist, sub_ang)
        else:
            ang = _unit_hash(f"{center_lat:.4f}:{center_lon:.4f}:g_ang:{idx}") * 360.0
            dist = max(
                0.12,
                radius_nm * math.sqrt(_unit_hash(f"{center_lat:.4f}:{center_lon:.4f}:g_dist:{idx}")),
            )
            p_lat, p_lon = offset_nm(center_lat, center_lon, dist, ang)

        d_lat = (p_lat - center_lat) * 60.0
        d_lon = (p_lon - center_lon) * 60.0 * math.cos(math.radians(center_lat))
        dist_nm = round(math.hypot(d_lat, d_lon), 2)
        brng = norm_deg(math.degrees(math.atan2(d_lon, d_lat)))

        struct_idx = int(_unit_hash(f"{p_lat:.5f}:{p_lon:.5f}:struct") * len(profile.structures))
        struct_name = profile.structures[struct_idx % len(profile.structures)]

        local_bias = int(round((_unit_hash(f"{p_lat:.5f}:{p_lon:.5f}:bias") - 0.45) * 18))
        score = 62 + local_bias
        if temp_ok:
            score += 8
        if not zone_ok:
            score -= 15

        if wind_known:
            ang_downwind = abs(((brng - downwind + 180.0) % 360.0) - 180.0)
            ang_wind = abs(((brng - wind_dir + 180.0) % 360.0) - 180.0)
            if wind_mph >= 14.0 and ang_downwind <= 45.0:
                score += 14
            elif wind_mph < 14.0 and ang_wind <= 60.0:
                score += 10
            if (
                gusts_mph is not None
                and gusts_mph - wind_mph >= 10.0
                and ang_downwind > 60.0
            ):
                score -= 5

        if tide_state in ("Incoming", "Outgoing") and struct_name in (
            "Channels", "Passes", "Current breaks", "Drop-offs", "Inlets",
        ):
            score += 11
        if tide_cycle == "Spring Tide" and tide_state != "Slack":
            score += 5
        if light_window in ("Dawn / Civil Twilight", "Dusk / Civil Twilight", "Night"):
            score += 5
        if precip_in is not None and precip_in > 0.25:
            score -= 6

        score = max(25, min(98, score))
        depth_jitter = (_unit_hash(f"{p_lat:.5f}:{p_lon:.5f}:depth") - 0.5) * 3.2
        est_depth = round(
            max(
                low_ft,
                min(
                    high_ft,
                    base_depth
                    + depth_jitter
                    + (1.5 if wind_mph is not None and wind_mph >= 16.0 else 0.0)
                    - (1.2 if cloud_pct is not None and cloud_pct >= 70.0 else 0.0),
                ),
            ),
            1,
        )

        wind_txt = (
            f"wind {wind_mph:.0f} mph {cardinal(wind_dir)}"
            + (f" (gusts {gusts_mph:.0f})" if gusts_mph is not None else "")
            if wind_known
            else "wind unavailable"
        )
        pressure_txt = (
            f"{pressure_hpa:.0f} hPa" if pressure_hpa is not None else "pressure unavailable"
        )
        spots.append(
            {
                "lat": p_lat,
                "lon": p_lon,
                "dist_nm": dist_nm,
                "bearing_deg": int(round(brng)) % 360,
                "cardinal": cardinal(brng),
                "structure": struct_name,
                "depth_ft": est_depth,
                "score": score,
                "reason": (
                    f"Search zone {cardinal(brng)}, {dist_nm} NM from center. Look for "
                    f"{struct_name.lower()} (structure type not confirmed here). "
                    f"Typical depth ~{est_depth} ft (species-range estimate). "
                    f"Conditions: {wind_txt}, {tide_txt}, "
                    f"{moon_phase}, {light_window}, {pressure_txt}."
                ),
            }
        )

    return spots


def build_species_heat_points(
    *,
    profile: SpeciesProfile,
    spots: list[dict[str, Any]],
    center_lat: float,
    center_lon: float,
) -> list[list[float]]:
    pts: list[list[float]] = []
    for sp in spots:
        w = round(max(0.15, min(1.0, (sp["score"] / 100.0) ** 1.35)), 3)
        pts.append([sp["lat"], sp["lon"], w])
    return pts


TEMP_SOURCE_LABEL = {
    "MEAS": "measured water temperature at a nearby NOAA station/buoy",
    "SST": "sea surface temperature (modeled)",
    "USER": "water temperature you entered",
    "AIR": "air temperature used as a proxy (no water temperature available)",
    "NONE": "unavailable",
}


def feeding_score(
    profile: SpeciesProfile,
    *,
    tide_state: str,
    tide_cycle: str,
    light_window: str,
    moon_phase: str,
    cloud_pct: float | None,
    precip_in: float | None,
    wind_mph: float | None,
) -> int:
    score = 70
    if tide_state in ("Incoming", "Outgoing"):
        score += 13
    if tide_cycle == "Spring Tide":
        score += 6
    if tide_state == "Incoming" and profile.favor_incoming_tide:
        score += 4
    elif tide_state == "Outgoing" and not profile.favor_incoming_tide:
        score += 4
    if light_window in ("Dawn / Civil Twilight", "Dusk / Civil Twilight"):
        score += 8
    elif light_window == "Night":
        score += 4
    if moon_phase in ("New Moon", "Full Moon"):
        score += 3
    if cloud_pct is not None and cloud_pct >= 70.0:
        score += 3
    if precip_in is not None and precip_in > 0.25:
        score -= 8
    if wind_mph is not None and wind_mph >= 25.0:
        score -= 10
    return max(20, min(98, score))


def feeding_label(score: int) -> str:
    if score >= 80:
        return "High"
    if score >= 62:
        return "Moderate"
    return "Low"


def summarize_species(
    *,
    profile: SpeciesProfile,
    spots: list[dict[str, Any]],
    zone_type: str,
    temp_f: float | None,
    temp_source: str,
    wind_mph: float | None,
    gusts_mph: float | None,
    wind_dir: float | None,
    cloud_pct: float | None,
    precip_in: float | None,
    pressure_hpa: float | None,
    tide_state: str,
    tide_cycle: str,
    moon_phase: str,
    light_window: str,
    clarity_level: str,
    data_completeness: float,
    forecast_window: str,
    context_notes: list[str] | None = None,
    spot_count: int = 20,
) -> dict[str, Any]:
    ranked = sorted(spots, key=lambda x: x["score"], reverse=True)
    top = ranked[0]
    windy = wind_mph is not None and wind_mph >= 14.0
    is_stained = clarity_level == "Stained / Choppy" or windy
    tackle = profile.lure_stained if is_stained else profile.lure_clear

    temp_low, temp_high = profile.preferred_temp_f
    zone_ok = zone_matches(profile, zone_type)
    temp_known = temp_f is not None
    temp_ok = temp_known and temp_low <= temp_f <= temp_high

    habitat_suitability: int | None
    if not temp_known:
        habitat_suitability = None
    else:
        habitat_suitability = 88 if temp_ok else 66
        if not zone_ok:
            habitat_suitability = max(20, habitat_suitability - 25)

    feeding_activity = feeding_score(
        profile,
        tide_state=tide_state,
        tide_cycle=tide_cycle,
        light_window=light_window,
        moon_phase=moon_phase,
        cloud_pct=cloud_pct,
        precip_in=precip_in,
        wind_mph=wind_mph,
    )
    activity_label = feeding_label(feeding_activity)

    confidence = 25
    confidence += {"MEAS": 16, "SST": 12, "USER": 12, "AIR": 4, "NONE": 0}[temp_source]
    confidence += round(15 * data_completeness)
    if tide_state not in ("Slack", "N/A"):
        confidence += 4
    if not zone_ok:
        confidence -= 10
    confidence = max(10, min(60, confidence))

    why: list[str] = []
    if temp_known:
        rng = f"{temp_low:.0f}-{temp_high:.0f}°F"
        src = TEMP_SOURCE_LABEL[temp_source]
        if temp_ok:
            why.append(f"{temp_f:.0f}°F ({src}) is inside the {rng} range for {profile.common_name}.")
        else:
            why.append(
                f"{temp_f:.0f}°F ({src}) is outside the preferred {rng} range, "
                "which lowers suitability."
            )
        if temp_source == "AIR":
            why.append("Air temperature is only a rough proxy for water temperature here.")
    else:
        why.append("No temperature data available: temperature was left out of the score.")
    if not zone_ok:
        why.append(
            f"{profile.common_name} is mainly a {profile.category.lower()} species; "
            f"the selected water type ({zone_type}) is a poor match, so scores are reduced."
        )
    if wind_mph is None or wind_dir is None:
        why.append("Wind data unavailable: wind-based positioning was skipped.")
    elif windy:
        why.append(
            f"Wind {wind_mph:.0f} mph from the {cardinal(wind_dir)} tends to push bait "
            f"toward the downwind ({cardinal(wind_dir + 180.0)}) side, so those zones score higher."
        )
    else:
        why.append(f"Light wind ({wind_mph:.0f} mph) keeps the up-wind side fishable.")
    if tide_state == "N/A":
        pass
    elif tide_state == "Slack":
        why.append("Slack tide: little current movement, so feeding activity is reduced.")
    else:
        pref = "favors" if profile.favor_incoming_tide else "does not specifically favor"
        why.append(
            f"{tide_state} tide gives moving water. {profile.common_name} {pref} an incoming tide."
        )
    if light_window in ("Dawn / Civil Twilight", "Dusk / Civil Twilight", "Night"):
        why.append(f"Low-light window ({light_window}) boosts predator feeding.")
    if is_stained:
        why.append("Stained/choppy water or wind: using the high-visibility lure set.")
    else:
        why.append("Clear water: using the natural, finesse lure set.")

    top_n = max(15, min(25, spot_count))
    return {
        "top": top,
        "ranked": ranked[:top_n],
        "tackle": tackle,
        "is_stained": is_stained,
        "habitat_suitability": habitat_suitability,
        "feeding_activity": feeding_activity,
        "activity_label": activity_label,
        "confidence": confidence,
        "why": why,
        "forage": profile.forage,
        "structures": profile.structures,
        "zone_ok": zone_ok,
        "notes": context_notes or [],
        "forecast_window": forecast_window,
    }
