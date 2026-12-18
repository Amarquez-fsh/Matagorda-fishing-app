"""Score marked spots (and structure types in general) against today's conditions.

Two sources of evidence, blended:
  1. RULES: a fishing-knowledge heuristic per structure type (how it fishes on a moving vs slack
     tide, spring vs neap flow, wind, water temp, light, clarity). These are rules of thumb I
     wrote, NOT fitted to data, so treat them as a starting point and edit the table below
     to match what you learn on your own water.
  2. YOUR CATCHES: logged catches within ~0.25 NM of a spot, weighted by how similar their
     conditions were to today's. The more catches a spot has, the more the final score leans
     on them (up to 60%).
"""
from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

from fishing import learn

# tide prefs: how good each tide stage is (0-1). spring: bonus on strong-flow (spring) tides.
# wind: (comfortable_low, comfortable_high, unfishable_at) in mph. temp: ideal water temp range.
# cold_boost: extra credit when water is cold (deep/steady structure holds fish).
# clear: preference for clear water (+) or tolerance of stain (0). night: bonus after dark.
STRUCTURES: dict[str, dict[str, Any]] = {
    "Oyster reefs & scattered shell": dict(
        color="#8d6e63", tide=dict(Incoming=0.8, Outgoing=1.0, Slack=0.35), spring=0.15,
        wind=(0, 15, 25), temp=(55, 88), clear=0.05,
        look="Points and edges of shell where current hits; fish the down-current side."),
    "Sand & mud flats": dict(
        color="#d9b44a", tide=dict(Incoming=1.0, Outgoing=0.6, Slack=0.4), spring=0.0,
        wind=(0, 12, 22), temp=(62, 90), clear=0.1,
        look="Edges where the flat drops to deeper water and potholes; on cold sunny days mud flats warm first."),
    "Seagrass & algal beds": dict(
        color="#2e9e4f", tide=dict(Incoming=0.9, Outgoing=0.7, Slack=0.5), spring=0.0,
        wind=(0, 10, 18), temp=(65, 88), clear=0.2,
        look="Sand potholes and grass edges; needs clear water, so avoid it when wind has it muddy."),
    "Estuarine marshes, drains & bayous": dict(
        color="#5c9e6e", tide=dict(Incoming=0.6, Outgoing=1.0, Slack=0.2), spring=0.2,
        wind=(0, 25, 35), temp=(50, 90), clear=0.0,
        look="Mouths of drains and cuts on a falling tide; fish the pinch points where water funnels out. Sheltered, so it fishes in wind."),
    "River deltas (Colorado River)": dict(
        color="#a1887f", tide=dict(Incoming=0.6, Outgoing=1.0, Slack=0.3), spring=0.1,
        wind=(0, 18, 28), temp=(50, 90), clear=0.0,
        look="Seams where fresh and salt water meet, mud lines, and current edges."),
    "Tidal passes & cuts": dict(
        color="#1e88e5", tide=dict(Incoming=1.0, Outgoing=1.0, Slack=0.1), spring=0.3,
        wind=(0, 15, 25), temp=(50, 92), clear=0.05,
        look="Eddies and seams on the edge of the current; best in strong flow, poor at slack or with wind against the current."),
    "Spoil & rookery islands": dict(
        color="#8e24aa", tide=dict(Incoming=0.8, Outgoing=0.9, Slack=0.4), spring=0.0,
        wind=(0, 18, 28), temp=(55, 90), clear=0.0,
        look="Leeward shorelines out of the wind, points, and shell or rock edges; watch for working birds."),
    "Navigation channels & dredge banks": dict(
        color="#00897b", tide=dict(Incoming=0.9, Outgoing=1.0, Slack=0.5), spring=0.1,
        wind=(0, 25, 35), temp=(40, 92), cold_boost=0.25, clear=0.0,
        look="Spoil-bank edges and drop-offs; the deeper edges hold fish in cold or rough weather."),
    "Granite jetties & rock riprap": dict(
        color="#546e7a", tide=dict(Incoming=0.9, Outgoing=0.9, Slack=0.4), spring=0.15,
        wind=(5, 22, 32), temp=(50, 92), clear=0.1,
        look="Down-current side and pockets between rocks; best in low light."),
    "Oil & gas rigs, wellheads & pilings": dict(
        color="#e53935", tide=dict(Incoming=0.8, Outgoing=0.8, Slack=0.6), spring=0.05,
        wind=(0, 18, 28), temp=(45, 92), cold_boost=0.1, clear=0.0,
        look="Down-current side of pilings and the shadow line; steady structure, less tide-dependent."),
    "Docks, piers, bulkheads & bridges": dict(
        color="#fb8c00", tide=dict(Incoming=0.85, Outgoing=0.9, Slack=0.5), spring=0.0,
        wind=(0, 22, 32), temp=(45, 92), cold_boost=0.15, night=0.4, clear=0.0,
        look="Shaded edges and current breaks behind pilings; lit docks after dark."),
    "Artificial reefs & living shorelines": dict(
        color="#3949ab", tide=dict(Incoming=0.9, Outgoing=0.9, Slack=0.45), spring=0.0,
        wind=(0, 14, 24), temp=(55, 90), clear=0.15,
        look="Edges of the reef or breakwater where current is broken; best in clear water."),
}
GENERIC = dict(color="#888888", tide=dict(Incoming=0.8, Outgoing=0.8, Slack=0.4), spring=0.1,
               wind=(0, 15, 28), temp=(50, 90), clear=0.0, look="")
STRUCTURE_NAMES = list(STRUCTURES)
COMPASS = {"N": 0, "NE": 45, "E": 90, "SE": 135, "S": 180, "SW": 225, "W": 270, "NW": 315}
W = dict(tide=3.0, wind=1.5, temp=1.5, light=0.5)


def _ang(a: float, b: float) -> float:
    d = abs(a - b) % 360
    return min(d, 360 - d)


def score_structure(name: str, cur: dict[str, Any], *, clarity: str | None = None,
                    faces: str | None = None) -> dict[str, Any]:
    """Rule score 0-100 plus short pros/cons. Components with no data are skipped."""
    p = STRUCTURES.get(name) or GENERIC
    comps: list[tuple[float, float, str]] = []   # (score 0-1, weight, text)

    # --- water movement (tide stage + spring/neap) ---
    st_ = cur.get("tide_state")
    if st_ in p["tide"]:
        s = p["tide"][st_]
        cyc = (cur.get("tide_cycle") or "").lower()
        note = f"{st_.lower()} tide"
        if st_ != "Slack" and "spring" in cyc:
            s, note = s + p["spring"], f"{st_.lower()} tide with strong spring flow"
        elif st_ != "Slack" and "neap" in cyc:
            s, note = s - p["spring"] / 2, f"{st_.lower()} tide, but weak neap flow"
        comps.append((max(0.0, min(1.0, s)), W["tide"], note))

    # --- wind speed (+ exposure if the edge direction is known) ---
    w = cur.get("wind_mph")
    if w is not None:
        lo, hi, mx = p["wind"]
        if w < lo:
            s = 0.6 + 0.4 * w / max(lo, 1)
        elif w <= hi:
            s = 1.0
        else:
            s = max(0.0, 1.0 - (w - hi) / max(mx - hi, 1))
        note = f"wind {w:.0f} mph"
        wd = cur.get("wind_dir_deg")
        if faces in COMPASS and wd is not None and w >= 5:
            diff = _ang(wd, COMPASS[faces])   # wind comes FROM wd; edge faces `faces`
            if diff <= 60 and w > hi * 0.8:
                s, note = s - 0.2, note + " blowing straight onto this edge"
            elif diff >= 120 and w > 10:
                s, note = s + 0.15, note + ", but this edge is sheltered"
        comps.append((max(0.0, min(1.0, s)), W["wind"], note))

    # --- water temperature ---
    t = cur.get("water_temp_f")
    if t is not None:
        lo, hi = p["temp"]
        d = 0 if lo <= t <= hi else (lo - t if t < lo else t - hi)
        s = math.exp(-0.5 * (d / 8.0) ** 2)
        note = f"water {t:.0f}°F"
        if t < 58 and p.get("cold_boost"):
            s, note = min(1.0, s + p["cold_boost"]), note + " (cold: deeper structure holds fish)"
        comps.append((s, W["temp"], note))

    # --- light ---
    lw = (cur.get("light_window") or "").lower()
    if lw:
        if "night" in lw:
            s, note = 0.5 + p.get("night", 0.0), "after dark"
        elif any(k in lw for k in ("dawn", "dusk", "sunrise", "sunset", "twilight", "evening")):
            s, note = 1.0, "low-light feeding window"
        else:
            s, note = 0.7, "bright daylight"
        comps.append((s, W["light"], note))

    if not comps:
        return {"score": 50, "pros": [], "cons": ["not enough current data to score"]}
    total = sum(s * w_ for s, w_, _ in comps) / sum(w_ for _, w_, _ in comps) * 100
    if clarity:
        total += (p["clear"] * 50) if clarity == "Clear" else -(p["clear"] * 50)
    pros = [n for s, _, n in comps if s >= 0.75]
    cons = [n for s, _, n in comps if s < 0.45]
    return {"score": round(max(0, min(100, total))), "pros": pros, "cons": cons}


def rank_types(cur: dict[str, Any], clarity: str | None = None) -> list[dict[str, Any]]:
    """General 'what to look for today' ranking of structure types."""
    out = []
    for n, p in STRUCTURES.items():
        r = score_structure(n, cur, clarity=clarity)
        out.append({"name": n, "look": p["look"], "color": p["color"], **r})
    return sorted(out, key=lambda r: r["score"], reverse=True)


def rank_spots(spot_rows: list[dict[str, Any]], catch_rows: list[dict[str, Any]],
               cur: dict[str, Any], clarity: str | None = None,
               near_nm: float = 0.25) -> list[dict[str, Any]]:
    """Rank the person's marked spots: rule score blended with nearby-catch similarity."""
    out = []
    for s in spot_rows:
        base = score_structure(s["structure"], cur, clarity=clarity, faces=s.get("faces"))
        near = [c for c in catch_rows
                if learn._hav_nm(s["lat"], s["lon"], c["lat"], c["lon"]) <= near_nm]
        learned, n_sim, baits, final = None, 0, [], base["score"]
        if near:
            sims = [(learn.similarity(cur, c["conditions"])[0], c) for c in near]
            learned = round(100 * (1 - math.exp(-sum(x for x, _ in sims) / 1.5)))
            n_sim = sum(1 for x, _ in sims if x >= learn.SIMILAR_AT)
            bw: dict[str, float] = defaultdict(float)
            for x, c in sims:
                lab = learn._bait_label(c)
                if lab and x > 0.3:
                    bw[lab] += x
            baits = [b for b, _ in sorted(bw.items(), key=lambda t: t[1], reverse=True)[:3]]
            wt = min(0.6, 0.12 * len(near))
            final = round((1 - wt) * base["score"] + wt * learned)
        out.append({"spot": s, "score": final, "rule_score": base["score"],
                    "learned_score": learned, "n_near": len(near), "n_similar": n_sim,
                    "pros": base["pros"], "cons": base["cons"], "baits": baits})
    return sorted(out, key=lambda r: r["score"], reverse=True)
