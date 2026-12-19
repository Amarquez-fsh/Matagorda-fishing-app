"""Today's recommended spots for the Conditions map.

Reuses the existing scoring instead of adding new rules:
  * structure.rank_spots: rules-of-thumb for the spot's structure type, blended with how
    similar the logged catches near that spot were to today's conditions.
  * learn.recommend: clusters of past catches that match today's conditions (these can sit
    where no spot is marked).

Works with an empty catch history (rule scores only), with no marked spots (catch hotspots
only), and with partly missing conditions (missing values are skipped by both scorers). If
nothing about today's conditions is known, nothing is recommended rather than guessing.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from fishing import learn, structure

MIN_SCORE = 45      # same cut-off the catch-log page uses for "orange"
DUP_NM = 0.25       # a catch hotspot this close to a recommended spot is the same place

# Imported files use free-form types ("Jetty", "Wreck"...). Map them to the structure types
# the scorer knows. Order matters: first match wins. Unmatched names still score, using the
# generic profile in structure.py.
_ALIASES: list[tuple[tuple[str, ...], str]] = [
    (("oyster", "shell"), "Oyster reefs & scattered shell"),
    (("artificial reef", "reef", "wreck", "barge", "living shore"), "Artificial reefs & living shorelines"),
    (("jetty", "jetties", "riprap", "rip rap", "rock", "breakwater", "groin"), "Granite jetties & rock riprap"),
    (("platform", "rig", "wellhead", "piling"), "Oil & gas rigs, wellheads & pilings"),
    (("pier", "dock", "bulkhead", "bridge", "causeway", "marina"), "Docks, piers, bulkheads & bridges"),
    (("pass", "inlet", "cut"), "Tidal passes & cuts"),
    (("channel", "drop", "ledge", "spoil bank", "dredge"), "Navigation channels & dredge banks"),
    (("grass", "seagrass", "algal"), "Seagrass & algal beds"),
    (("creek", "drain", "bayou", "marsh", "outflow"), "Estuarine marshes, drains & bayous"),
    (("river", "delta"), "River deltas (Colorado River)"),
    (("island", "rookery"), "Spoil & rookery islands"),
    (("flat", "sand", "mud"), "Sand & mud flats"),
]


def scoring_type(name: str | None) -> str:
    """Closest structure type the scorer knows, else the name unchanged (generic profile)."""
    name = (name or "").strip()
    if name in structure.STRUCTURES:
        return name
    low = name.lower()
    for keys, target in _ALIASES:
        if any(k in low for k in keys):
            return target
    return name


def current_conditions(**features: Any) -> dict[str, Any]:
    """Feature dict in the shape learn.py / structure.py expect. Unknown values are dropped."""
    return {k: v for k, v in features.items() if v is not None and v != "N/A"}


def _near_species(spot: dict[str, Any], pool: list[dict[str, Any]], near_nm: float) -> list[str]:
    n: dict[str, int] = defaultdict(int)
    for c in pool:
        if learn._hav_nm(spot["lat"], spot["lon"], c["lat"], c["lon"]) <= near_nm:
            n[c["species"]] += 1
    return [f"{k} ×{v}" for k, v in sorted(n.items(), key=lambda t: t[1], reverse=True)]


def recommended_spots(
    spots: list[dict[str, Any]],
    catches: list[dict[str, Any]],
    cur: dict[str, Any],
    *,
    clarity: str | None = None,
    species: str | None = None,
    center: tuple[float, float] | None = None,
    max_dist_nm: float | None = None,
    spot_limit: int = 6,
    hotspot_limit: int = 3,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Return (recommendations sorted by score, notes explaining anything missing)."""
    notes: list[str] = []
    if not any(k in cur for k in ("tide_state", "wind_mph", "water_temp_f", "light_window")):
        return [], ["Today's conditions are unavailable, so no spots are recommended."]

    pool = [c for c in catches if species is None or c.get("species") == species]
    if catches and not pool:
        notes.append(f"No logged catches for {species} yet; spots are scored on rules only.")
    elif not catches:
        notes.append("No catches logged yet; spots are scored on rules only.")

    def in_range(p: dict[str, Any]) -> bool:
        return (center is None or max_dist_nm is None
                or learn._hav_nm(center[0], center[1], p["lat"], p["lon"]) <= max_dist_nm)

    recs: list[dict[str, Any]] = []

    # --- marked spots (including imported ones) ---
    view = [{**s, "structure": scoring_type(s["structure"]), "_shown": s["structure"]}
            for s in spots if in_range(s)]
    for r in structure.rank_spots(view, pool, cur, clarity)[:spot_limit]:
        if r["score"] < MIN_SCORE:
            continue
        s = r["spot"]
        recs.append({
            "kind": "marked spot", "lat": s["lat"], "lon": s["lon"],
            "name": s.get("name") or s["_shown"], "structure": s["_shown"],
            "score": r["score"], "rule_score": r["rule_score"],
            "learned_score": r["learned_score"], "n_near": r["n_near"],
            "n_similar": r["n_similar"], "species": _near_species(s, pool, 0.25),
            "baits": list(r["baits"]), "why": list(r["pros"]), "cons": list(r["cons"]),
            "confidence": None, "notes": s.get("notes") or "",
        })

    # --- catch hotspots that match today's conditions ---
    if pool:
        try:
            hot = learn.recommend(pool, cur, center=center, max_dist_nm=max_dist_nm)
        except Exception as e:  # bad rows must not take the map down
            hot = []
            notes.append(f"Catch history could not be scored ({type(e).__name__}).")
        added = 0
        for h in hot:
            if added >= hotspot_limit or h["score"] < MIN_SCORE:
                break
            dup = next((r for r in recs
                        if learn._hav_nm(r["lat"], r["lon"], h["lat"], h["lon"]) <= DUP_NM), None)
            baits = [b for b, _ in h["top_baits"]]
            if dup is not None:
                if not dup["baits"]:
                    dup["baits"] = baits
                continue
            recs.append({
                "kind": "catch history", "lat": h["lat"], "lon": h["lon"],
                "name": "Catch hotspot", "structure": None,
                "score": h["score"], "rule_score": None, "learned_score": h["score"],
                "n_near": h["n_catches"], "n_similar": h["n_similar"],
                "species": [f"{k} ×{v}" for k, v in h["species"].items()],
                "baits": baits, "why": list(h["why"]), "cons": [],
                "confidence": h["confidence"], "notes": "",
            })
            added += 1

    recs.sort(key=lambda r: r["score"], reverse=True)
    if not recs:
        notes.append(f"No saved spot or catch history scores {MIN_SCORE}+ for today's conditions "
                     "within the search radius.")
    return recs, notes
