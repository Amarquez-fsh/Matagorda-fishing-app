"""Learn from logged catches: which spots have produced under conditions like today's?

Method (deliberately simple and explainable, no training step):
  1. Compare current conditions with the conditions of every logged catch. Each feature gets a
     0-1 similarity (Gaussian for numbers, circular for wind direction, match for categories);
     they are combined by a weighted geometric mean, so one big mismatch really counts.
  2. Group catches into spots (leader clustering by distance).
  3. Spot score = saturating sum of the similarities of its catches (older catches count a bit
     less). More matching catches => higher, with diminishing returns.
New catches change the result immediately.

Limits: it only sees successes, so places you fish a lot look better. It cannot know about
spots you never fished. Treat low-count spots as hints, not facts.
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Iterable

from fishing.geo import cardinal

# name, kind, scale (std-dev in feature units), weight
FEATURES: list[tuple[str, str, float | None, float]] = [
    ("water_temp_f", "num", 5.0, 2.0),
    ("air_temp_f", "num", 8.0, 1.0),
    ("wind_mph", "num", 6.0, 1.5),
    ("wind_dir_deg", "circ", 45.0, 1.0),
    ("pressure_d3", "num", 1.5, 1.0),
    ("cloud_pct", "num", 30.0, 0.5),
    ("tide_state", "cat", None, 1.5),
    ("tide_cycle", "cat", None, 0.5),
    ("light_window", "cat", None, 1.0),
]
LABELS = {
    "water_temp_f": "water temp", "air_temp_f": "air temp", "wind_mph": "wind speed",
    "wind_dir_deg": "wind direction", "pressure_d3": "pressure change", "cloud_pct": "cloud",
    "tide_state": "tide", "tide_cycle": "tide cycle", "light_window": "light",
}
MIN_WEIGHT = 3.0        # need at least this much comparable evidence to score a pair
SIMILAR_AT = 0.6        # a catch counts as "under similar conditions" at or above this


def _fmt(name: str, v: Any) -> str:
    if v is None:
        return "n/a"
    if name in ("water_temp_f", "air_temp_f"):
        return f"{v:.0f}°F"
    if name == "wind_mph":
        return f"{v:.0f} mph"
    if name == "wind_dir_deg":
        return cardinal(v)
    if name == "pressure_d3":
        return f"{v:+.1f} hPa/3h"
    if name == "cloud_pct":
        return f"{v:.0f}%"
    return str(v)


def describe(f: dict[str, Any]) -> str:
    parts = [f"{LABELS[n]} {_fmt(n, f.get(n))}" for n, *_ in FEATURES if f.get(n) is not None]
    return " · ".join(parts) or "no data"


def similarity(cur: dict[str, Any], past: dict[str, Any]) -> tuple[float, dict[str, float]]:
    log_sum, wsum, parts = 0.0, 0.0, {}
    for name, kind, scale, w in FEATURES:
        a, b = cur.get(name), past.get(name)
        if a is None or b is None:
            continue
        if kind == "num":
            k = math.exp(-0.5 * ((a - b) / scale) ** 2)
        elif kind == "circ":
            if (cur.get("wind_mph") or 0) < 3 or (past.get("wind_mph") or 0) < 3:
                continue  # direction is meaningless in near-calm
            d = abs(a - b) % 360
            d = min(d, 360 - d)
            k = math.exp(-0.5 * (d / scale) ** 2)
        else:
            if "N/A" in (a, b):
                continue
            if a == b:
                k = 1.0
            elif name == "tide_state" and "Slack" in (a, b):
                k = 0.6
            else:
                k = 0.3
        k = max(k, 0.02)
        log_sum += w * math.log(k)
        wsum += w
        parts[name] = k
    if wsum < MIN_WEIGHT:
        return 0.0, parts
    return math.exp(log_sum / wsum), parts


def _hav_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 3440.065 * math.asin(min(1.0, math.sqrt(a)))


def _bait_label(c: dict[str, Any]) -> str:
    name = (c.get("bait_name") or c.get("bait_type") or "").strip()
    color = (c.get("color") or "").strip()
    return f"{name} ({color})" if name and color else name or color


def recommend(
    catches: list[dict[str, Any]],
    current: dict[str, Any],
    *,
    species: str | Iterable[str] | None = None,
    center: tuple[float, float] | None = None,
    max_dist_nm: float | None = None,
    cluster_nm: float = 0.3,
    half_life_days: float = 730.0,
) -> list[dict[str, Any]]:
    now = datetime.now(timezone.utc)
    wanted = None if species is None else {species} if isinstance(species, str) else set(species)
    pool = [
        c for c in catches
        if (wanted is None or c["species"] in wanted)
        and (center is None or max_dist_nm is None
             or _hav_nm(center[0], center[1], c["lat"], c["lon"]) <= max_dist_nm)
    ]

    clusters: list[dict[str, Any]] = []
    for c in sorted(pool, key=lambda x: x["caught_at"]):
        best, best_d = None, cluster_nm
        for cl in clusters:
            d = _hav_nm(cl["lat"], cl["lon"], c["lat"], c["lon"])
            if d <= best_d:
                best, best_d = cl, d
        if best is None:
            best = {"lat": c["lat"], "lon": c["lon"], "members": []}
            clusters.append(best)
        best["members"].append(c)
        best["lat"] = sum(m["lat"] for m in best["members"]) / len(best["members"])
        best["lon"] = sum(m["lon"] for m in best["members"]) / len(best["members"])

    out = []
    for cl in clusters:
        scored, total = [], 0.0
        for m in cl["members"]:
            sim, parts = similarity(current, m["conditions"])
            age = max(0.0, (now - m["caught_dt"]).total_seconds() / 86400.0)
            total += sim * 0.5 ** (age / half_life_days)
            scored.append((sim, parts, m))
        scored.sort(key=lambda t: t[0], reverse=True)
        sim_b, parts_b, best_c = scored[0]
        n_sim = sum(1 for s, _, _ in scored if s >= SIMILAR_AT)

        bait_w: dict[str, float] = defaultdict(float)
        species_n: dict[str, int] = defaultdict(int)
        for s, _, m in scored:
            lab = _bait_label(m)
            if lab and s > 0.3:
                bait_w[lab] += s
            species_n[m["species"]] += 1

        matched = sorted(
            ((n, k) for n, k in parts_b.items() if k >= 0.75),
            key=lambda t: t[1] * dict((x[0], x[3]) for x in FEATURES)[t[0]], reverse=True,
        )[:5]
        why = [
            f"{LABELS[n]}: {_fmt(n, best_c['conditions'].get(n))} then, {_fmt(n, current.get(n))} now"
            for n, _ in matched
        ]
        out.append({
            "lat": cl["lat"], "lon": cl["lon"],
            "score": round(100 * (1 - math.exp(-total / 1.5))),
            "n_catches": len(scored), "n_similar": n_sim,
            "best_similarity": round(sim_b, 2),
            "best_catch": best_c, "why": why,
            "top_baits": sorted(bait_w.items(), key=lambda t: t[1], reverse=True)[:3],
            "species": dict(species_n),
            "confidence": "Medium-high" if n_sim >= 5 else "Medium" if n_sim >= 2
            else f"Low ({len(scored)} logged)",
        })
    out.sort(key=lambda r: r["score"], reverse=True)
    return out
