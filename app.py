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
        c_dist = radius_nm * (0.18 + 0.68 * math.sqrt(_unit_hash(f"{center_lat:.4f}:{center_lon:.4f}:c_dist:{c_idx}")))
        c_lat, c_lon = offset_nm(center_lat, center_lon, c_dist, c_ang)
        clusters.append((c_lat, c_lon))

    spots: list[dict[str, Any]] = []
    for idx in range(max(25, num_spots)):
        if idx < num_clusters * 7:
            c_lat, c_lon = clusters[idx % num_clusters]
            sub_ang = _unit_hash(f"{center_lat:.4f}:{center_lon:.4f}:s_ang:{idx}") * 360.0
            sub_dist = max(0.08, radius_nm * (0.04 + 0.22 * _unit_hash(f"{center_lat:.4f}:{center_lon:.4f}:s_dist:{idx}")))
            p_lat, p_lon = offset_nm(c_lat, c_lon, sub_dist, sub_ang)
        else:
            ang = _unit_hash(f"{center_lat:.4f}:{center_lon:.4f}:g_ang:{idx}") * 360.0
            dist = max(0.12, radius_nm * math.sqrt(_unit_hash(f"{center_lat:.4f}:{center_lon:.4f}:g_dist:{idx}")))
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
