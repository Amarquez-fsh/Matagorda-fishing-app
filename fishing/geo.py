"""Small geographic helpers (bearings, distances, compass points)."""
from __future__ import annotations

import math





def norm_deg(deg: float) -> float:
    return deg % 360.0


def cardinal(deg: float) -> str:
    dirs = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    return dirs[int((norm_deg(deg) + 22.5) // 45.0) % 8]


def calc_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, [lat1, lon1, lat2, lon2])
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    )
    c = 2 * math.asin(math.sqrt(a))
    return round(c * 3440.065, 1)


def offset_nm(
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


def ang_diff(a: float, b: float) -> float:
    return abs(((a - b + 180.0) % 360.0) - 180.0)
