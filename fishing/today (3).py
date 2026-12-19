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

import math
from collections import defaultdict
from collections.abc import Sequence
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


IMPORT_TAG = "[Imported from"
AFFINITY_BONUS = 8   # points added when a spot's structure is one the selected species favor


def spot_source(spot: dict[str, Any]) -> str:
    """'imported' for spots saved by the import page (tagged in their notes), else 'marked'."""
    return "imported" if IMPORT_TAG in (spot.get("notes") or "") else "marked"


def _has_point(row: Any) -> bool:
    """True when the row has a real, in-range lat/lon (not None, NaN, text or out of range)."""
    try:
        la, lo = float(row["lat"]), float(row["lon"])
    except (KeyError, TypeError, ValueError):
        return False
    return math.isfinite(la) and math.isfinite(lo) and -90 <= la <= 90 and -180 <= lo <= 180


def species_list(species: str | Sequence[str] | None) -> list[str]:
    if species is None:
        return []
    return [species] if isinstance(species, str) else [x for x in species if x]


def _affinity(structure_name: str, profiles: dict[str, Any] | None) -> list[str]:
    """Selected species whose favored structures (species.py) match this spot's structure."""
    if not profiles:
        return []
    mine = scoring_type(structure_name)
    return [n for n, p in profiles.items()
            if any(scoring_type(x) == mine for x in getattr(p, "structures", []))]


def _past_notes(spot: dict[str, Any], pool: list[dict[str, Any]], near_nm: float = 0.25,
                limit: int = 3) -> list[str]:
    near = [c for c in pool
            if learn._hav_nm(spot["lat"], spot["lon"], c["lat"], c["lon"]) <= near_nm]
    near.sort(key=lambda c: c["caught_dt"], reverse=True)
    out = []
    for c in near[:limit]:
        bits = [f"{c['caught_dt']:%b %d, %Y}: {c['species']}"]
        try:
            if c.get("length_in"):
                bits.append(f"{float(c['length_in']):g} in")
        except (TypeError, ValueError):
            pass
        bait = " ".join(x for x in (c.get("bait_name"), c.get("color")) if x)
        if bait:
            bits.append(f"on {bait}")
        line = ", ".join(bits)
        if c.get("notes"):
            line += f" ({str(c['notes']).strip()[:90]})"
        out.append(line)
    return out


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
    species: str | Sequence[str] | None = None,
    profiles: dict[str, Any] | None = None,
    center: tuple[float, float] | None = None,
    max_dist_nm: float | None = None,
    spot_limit: int = 6,
    hotspot_limit: int = 3,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Return (recommendations sorted by score, notes explaining anything missing).

    Never raises on empty or partly bad input: None / empty spots or catches, rows with no
    usable location, catches with no date or conditions, and a missing `cur` are all handled.
    """
    notes: list[str] = []
    cur = cur or {}
    raw_spots, raw_catches = spots or [], catches or []
    spots = [{**s, "structure": s.get("structure") or "Other"} for s in raw_spots if _has_point(s)]
    # learn.py needs a date and a conditions dict on every catch
    catches = [{**c, "conditions": c["conditions"] if isinstance(c.get("conditions"), dict) else {}}
               for c in raw_catches
               if _has_point(c) and c.get("species") and c.get("caught_dt") is not None]
    skipped = (len(raw_spots) - len(spots)) + (len(raw_catches) - len(catches))
    if skipped:
        notes.append(f"{skipped} saved row(s) were skipped because their location, species or "
                     "date is missing.")
    if not any(k in cur for k in ("tide_state", "wind_mph", "water_temp_f", "light_window")):
        return [], notes + ["Today's conditions are unavailable, so no spots are recommended."]

    wanted = species_list(species)
    pool = [c for c in catches if not wanted or c.get("species") in wanted]
    if catches and not pool:
        notes.append(f"No logged catches for {', '.join(wanted)} yet; spots are scored on rules only.")
    elif not catches:
        notes.append("No catches logged yet; spots are scored on rules only.")

    def in_range(p: dict[str, Any]) -> bool:
        return (center is None or max_dist_nm is None
                or learn._hav_nm(center[0], center[1], p["lat"], p["lon"]) <= max_dist_nm)

    recs: list[dict[str, Any]] = []

    # --- marked spots (including imported ones) ---
    view = [{**s, "structure": scoring_type(s["structure"]), "_shown": s["structure"]}
            for s in spots if in_range(s)]
    try:
        ranked = structure.rank_spots(view, pool, cur, clarity)
    except Exception as e:
        ranked = []
        notes.append(f"Saved spots could not be scored ({type(e).__name__}: {str(e)[:80]}).")
    for r in ranked:
        s_ = r["spot"]
        fav = _affinity(s_["_shown"], profiles)
        r["score"] = min(100, r["score"] + (AFFINITY_BONUS if fav else 0))
        r["fav"] = fav
    ranked.sort(key=lambda r: r["score"], reverse=True)
    for r in ranked[:spot_limit]:
        if r["score"] < MIN_SCORE:
            continue
        s = r["spot"]
        why = list(r["pros"])
        if r["fav"]:
            why.append("favored structure for " + ", ".join(r["fav"]))
        recs.append({
            "kind": "marked spot", "source": spot_source(s), "lat": s["lat"], "lon": s["lon"],
            "name": s.get("name") or s["_shown"], "structure": s["_shown"],
            "score": r["score"], "rule_score": r["rule_score"],
            "learned_score": r["learned_score"], "n_near": r["n_near"],
            "n_similar": r["n_similar"], "species": _near_species(s, pool, 0.25),
            "baits": list(r["baits"]), "why": why, "cons": list(r["cons"]),
            "past": _past_notes(s, pool), "faces": s.get("faces"),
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
                "kind": "catch history", "source": "catches", "lat": h["lat"], "lon": h["lon"],
                "name": "Catch hotspot", "structure": None,
                "score": h["score"], "rule_score": None, "learned_score": h["score"],
                "n_near": h["n_catches"], "n_similar": h["n_similar"],
                "species": [f"{k} ×{v}" for k, v in h["species"].items()],
                "baits": baits, "why": list(h["why"]), "cons": [],
                "past": _past_notes(h, pool, 0.3), "faces": None,
                "confidence": h["confidence"], "notes": "",
            })
            added += 1

    recs.sort(key=lambda r: r["score"], reverse=True)
    if not recs:
        notes.append(f"No saved spot or catch history scores {MIN_SCORE}+ for today's conditions "
                     "within the search radius.")
    return recs, notes
