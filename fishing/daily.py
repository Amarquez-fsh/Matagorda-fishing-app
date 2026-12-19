"""Daily report: a scannable fishing briefing for today.

`build_report` turns the page's current data into a plain dict (easy to test and to export);
`render_daily_page` shows it; `to_markdown` / `to_html` / `to_text` make the copy / download /
print versions. No extra dependencies.
"""
from __future__ import annotations

import html
from datetime import datetime
from typing import Any

import streamlit as st

from fishing import learn, net, structure, today
from fishing.forecast import best_times, hourly_feeding
from fishing.formatting import fmt_duration, fmt_hour, fmt_local
from fishing.geo import cardinal
from fishing.noaa import fetch_tide_events
from fishing.scoring import TEMP_SOURCE_LABEL, generate_all_candidate_spots, summarize_species
from fishing.species import SPECIES_DB
from fishing.weather import forecast_hours

# ---------- Texas / Matagorda coast priorities ----------

COOL_F = 68.0
# (name keys, always-on bonus, extra bonus in cool conditions, local note)
TX_PRIORITY = (
    (("black drum",), 5, 6,
     "A Matagorda staple all year. In cool water they school on shell and channel edges; "
     "fish live shrimp, crab or cut bait on the bottom."),
    (("sheepshead",), 3, 8,
     "Cool-season fish on pilings, jetty rock, bridges and bulkheads; fiddler crab, shrimp or "
     "oyster fished tight to the structure."),
    (("red drum", "redfish"), 6, 3,
     "The backbone of the Matagorda system: marsh drains, shell and grass edges, and cuts on "
     "moving tide."),
    (("spotted seatrout", "speckled", "sea trout"), 5, 2,
     "Cooler water pushes them to deeper holes and channel edges; slow soft plastics or live "
     "shrimp under a cork."),
    (("flounder",), 0, 8,
     "A cool-front fish: mud and sand edges, drains and cuts on a falling tide. Boosted only "
     "in cooler conditions."),
)


def _is_cool(temp_f: float | None, month: int) -> bool:
    if temp_f is not None:
        return temp_f < COOL_F
    return month in (11, 12, 1, 2, 3)


def local_priority(name: str, common: str, temp_f: float | None, month: int) -> tuple[int, str | None]:
    """(ranking bonus, local note) for the Texas coast species that matter most."""
    cool = _is_cool(temp_f, month)
    key = f"{name} {common}".lower()
    for keys, always, cool_bonus, note in TX_PRIORITY:
        if any(k in key for k in keys):
            bonus = always + (cool_bonus if cool else 0)
            return (bonus, note) if bonus else (0, None)
    return 0, None


def regional_structures(temp_f: float | None, month: int) -> list[tuple[str, str]]:
    """Extra structure types to look for on the Matagorda / Texas coast today."""
    always = [
        ("Shell reefs and scattered shell", "Redfish and black drum hold on oyster shell all year."),
        ("Marsh drains, guts and cuts", "Bait funnels out on a falling tide; redfish, trout and "
                                        "flounder wait at the mouth."),
    ]
    if _is_cool(temp_f, month):
        return [
            ("Deep channel edges and dredged holes",
             "Trout and drum stack in deeper, steadier water after fronts."),
            ("Pilings, bridge supports and jetty rock",
             "Sheepshead are at their best here in cool water."),
            ("Mud and sand edges beside drains",
             "Flounder ambush bait here on cooler, falling water."),
            ("Dark mud flats in afternoon sun",
             "The warmest shallow water draws redfish and trout on cold days."),
        ] + always
    return [
        ("Grass flat edges and potholes", "Trout and redfish feed here on warm mornings and evenings."),
        ("Shoreline points with moving water", "Bait and wind-driven current concentrate feeding fish."),
    ] + always


# ---------- scoring helpers ----------


def score_species(
    names: list[str], *, lat: float, lon: float, radius_nm: float, base: dict[str, Any],
    temp_key: str, clarity: str, completeness: float, notes: list[str],
) -> dict[str, dict[str, Any]]:
    """Run the existing per-species scoring for each name. `base` is the shared conditions
    dict (everything the scorers take except `profile`)."""
    out: dict[str, dict[str, Any]] = {}
    for n in names:
        prof = SPECIES_DB[n]
        common = dict(profile=prof, **base)
        spots = generate_all_candidate_spots(
            center_lat=lat, center_lon=lon, radius_nm=radius_nm, **common)
        summ = summarize_species(
            spots=spots, temp_source=temp_key, clarity_level=clarity,
            data_completeness=completeness, forecast_window="Now (current conditions)",
            context_notes=notes, **common)
        out[n] = {"profile": prof, "spots": spots, "summary": summ}
    return out


def ease_score(summary: dict[str, Any]) -> int:
    f, h = summary["feeding_activity"], summary["habitat_suitability"]
    return round(0.6 * f + 0.4 * h) if h is not None else round(f)


def ease_label(score: int) -> str:
    return ("Easiest" if score >= 75 else "Good" if score >= 60
            else "Fair" if score >= 45 else "Tough")


def _dm(lat: float, lon: float) -> str:
    def part(v: float, pos: str, neg: str) -> str:
        d = int(abs(v))
        return f"{d}°{(abs(v) - d) * 60:06.3f}'{pos if v >= 0 else neg}"
    return f"{part(lat, 'N', 'S')} {part(lon, 'E', 'W')}"


def _history(name: str, catches: list[dict[str, Any]], cur: dict[str, Any]) -> tuple[str, int]:
    """(note, number of catches in conditions like today's)."""
    mine = [c for c in (catches or []) if c.get("species") == name]
    if not mine:
        return "No catches of this species logged yet.", 0
    try:
        sim = sum(1 for c in mine if learn.similarity(cur, c["conditions"])[0] >= learn.SIMILAR_AT)
    except Exception:
        sim = 0
    return (f"{len(mine)} logged catch{'es' if len(mine) != 1 else ''}, "
            f"{sim} in conditions like today's."), sim


def _best_windows(
    profile: Any, hourly: dict[str, Any] | None, *, lat: float, lon: float, moon_phase: str,
    fresh: bool, tide_info: dict[str, Any] | None, now_utc: datetime, tz: Any, hours_n: int = 24,
) -> tuple[list[str], int, str | None]:
    """(best-time lines, thunder hours, note if unavailable) for the next `hours_n` hours."""
    if hourly is None:
        return [], 0, "Hourly forecast unavailable, so best times are not shown."
    try:
        hours = forecast_hours(hourly, now_utc, hours_n)
        if not hours:
            return [], 0, "The hourly forecast has no upcoming hours."
        events = None
        if not fresh and tide_info:
            try:
                events = fetch_tide_events(tide_info["station_id"], now_utc)
            except Exception:
                events = None
        rows = hourly_feeding(profile, hours, lat=lat, lon=lon, moon_phase=moon_phase,
                              tide_events=events)
        best = best_times(rows)
    except Exception as e:
        return [], 0, f"Best times could not be computed ({net.short_err(e)})."
    lines: list[str] = []
    if best["flat"]:
        lines.append("Every hour scores about the same.")
    for r in best["ranges"]:
        when = fmt_hour(r["start"], tz, now_utc)
        if r["hours"] > 1:
            when += f" to {fmt_hour(r['end'], tz, now_utc)}"
        why = ", ".join(r["drivers"]) or "no single factor stands out"
        lines.append(f"{when}: {r['peak']}% ({r['label']}); {why}")
    if not lines:
        lines.append("No hour is recommended in the next 24 hours.")
    return lines, int(best["excluded_thunder"] or 0), None


# ---------- report data ----------


def build_report(
    *, mode: str, selected: list[str], ranked_species: dict[str, dict[str, Any]],
    spots_recs: list[dict[str, Any]], spot_notes: list[str], saved_spots: list[dict[str, Any]],
    saved_catches: list[dict[str, Any]], saved_err: str | None, cur: dict[str, Any],
    clarity: str, lat: float, lon: float, radius_nm: float, val: dict[str, Any],
    trends: dict[str, Any] | None, tide_info: dict[str, Any] | None, tide_state: str,
    temp_f: float | None, temp_key: str, moon_phase: str, light_window: str,
    errors: dict[str, str], best_lines: list[str], best_note: str | None, thunder_hours: int,
    when_text: str, tz: Any,
) -> dict[str, Any]:
    try:
        month = datetime.now(tz).month
    except Exception:
        month = datetime.now().month

    # ---- species ----
    species = []
    for n, d in ranked_species.items():
        sm = d["summary"]
        e = ease_score(sm)
        note, n_sim = _history(n, saved_catches, cur)
        bonus, local_note = local_priority(
            n, getattr(d.get("profile"), "common_name", "") or "", temp_f, month)
        species.append({
            "name": n, "ease": e, "label": ease_label(e), "feeding": sm["feeding_activity"],
            "feeding_label": sm["activity_label"], "habitat": sm["habitat_suitability"],
            "confidence": sm["confidence"], "why": list(sm["why"]), "tackle": dict(sm["tackle"]),
            "stained": bool(sm["is_stained"]), "forage": list(sm["forage"]),
            "structures": list(sm["structures"]), "zone_ok": bool(sm["zone_ok"]),
            "history": note, "n_similar": n_sim, "selected": n in selected,
            "bonus": bonus, "local_note": local_note,
        })
    # Local Texas-coast priority nudges the ranking; ties go to your picks, then catch history.
    species.sort(key=lambda x: (x["ease"] + x["bonus"], x["selected"], x["n_similar"]),
                 reverse=True)

    # ---- conditions ----
    wind = val.get("wind_speed_mph")
    wtxt = "n/a" if wind is None else f"{wind:.0f} mph" + (
        f" {cardinal(val['wind_dir_deg'])}" if val.get("wind_dir_deg") is not None else "")
    if val.get("wind_gusts_mph") is not None:
        wtxt += f" (gusts {val['wind_gusts_mph']:.0f})"
    ptxt = "n/a" if val.get("pressure_hpa") is None else f"{val['pressure_hpa']:.0f} hPa"
    if trends and trends.get("pressure_label"):
        d3 = trends.get("pressure_d3")
        ptxt += f", {trends['pressure_label'].lower()}" + ("" if d3 is None else f" ({d3:+.1f} hPa / 3 h)")
    if tide_info:
        tide_txt = (f"{tide_info['state']}; next {tide_info['next_type'].lower()} in "
                    f"{fmt_duration(tide_info['mins_to_next'])} (~{fmt_local(tide_info['next_time'], tz)})")
    else:
        tide_txt = "N/A (freshwater)" if tide_state == "N/A" else f"{tide_state} (manual or unavailable)"
    conditions = [
        ("Air", "n/a" if val.get("air_temp_f") is None else f"{val['air_temp_f']:.0f}°F"),
        ("Wind", wtxt),
        ("Pressure", ptxt),
        ("Water temp", "n/a" if temp_f is None else f"{temp_f:.0f}°F ({TEMP_SOURCE_LABEL[temp_key]})"),
        ("Tide", tide_txt),
        ("Light / moon", f"{light_window}; {moon_phase}"),
        ("Clarity (your input)", clarity),
    ]
    expected = []
    if trends:
        for k in (6, 12):
            o = trends["outlook"].get(k)
            if o:
                bits = []
                if o["max_wind_mph"] is not None:
                    bits.append(f"wind up to {o['max_wind_mph']:.0f} mph"
                                + ("" if o["max_gust_mph"] is None else f" (gusts {o['max_gust_mph']:.0f})"))
                if o["rain_in"] is not None:
                    bits.append(f"rain {o['rain_in']:.2f} in")
                if o["pressure_change_hpa"] is not None:
                    bits.append(f"pressure {o['pressure_change_hpa']:+.1f} hPa")
                if bits:
                    expected.append(f"Next {k} h: " + ", ".join(bits))
    if tide_info:
        expected.append(f"Tide turns to {tide_info['next_type'].lower()} around "
                        f"{fmt_local(tide_info['next_time'], tz)}.")
    exp_short = "; ".join(expected[:1] + expected[-1:]) if expected else "forecast unavailable"

    # ---- spots ----
    spot_rows = []
    for i, r in enumerate(spots_recs, start=1):
        spot_rows.append({
            "rank": i, "name": r["name"], "structure": r.get("structure"), "kind": r["kind"],
            "source": r.get("source"), "score": r["score"], "lat": r["lat"], "lon": r["lon"],
            "coords": f"{r['lat']:.5f}, {r['lon']:.5f}", "dm": _dm(r["lat"], r["lon"]),
            "faces": r.get("faces"), "why": r["why"], "cons": r["cons"], "species": r["species"],
            "baits": r["baits"], "past": r.get("past", []), "confidence": r.get("confidence"),
            "n_near": r.get("n_near"), "n_similar": r.get("n_similar"),
            "conditions": f"Now: {wtxt}, tide {tide_state if tide_state != 'N/A' else 'n/a'}. "
                          f"Expected: {exp_short}",
        })

    # ---- structure types ----
    have: dict[str, int] = {}
    for s in saved_spots or []:
        k = today.scoring_type(s.get("structure"))
        have[k] = have.get(k, 0) + 1
    pr = (trends or {}).get("pressure_label")
    structures = []
    for r in structure.rank_types(cur, clarity)[:6]:
        prof = structure.STRUCTURES.get(r["name"], {})
        clr = prof.get("clear", 0)
        if clarity == "Clear":
            water = "suits clear water" if clr > 0.1 else "does not rely on clear water"
        else:
            water = "holds up in stained or choppy water" if clr < 0.05 else "fishes best when the water is clear"
        why = list(r["pros"]) or ["no single factor stands out today"]
        structures.append({
            "name": r["name"], "score": r["score"], "look": r["look"], "why": why,
            "cons": list(r["cons"]), "water": water, "saved": have.get(r["name"], 0),
        })
    regional = regional_structures(temp_f, month) if mode != "Freshwater Mode" else []

    # ---- caveats ----
    cav = []
    if any(s["confidence"] >= 60 for s in species):
        cav.append("Species confidence is capped at 60% until real habitat and depth data exist.")
    if temp_key == "AIR":
        cav.append("Water temperature is estimated from air temperature, which is only a rough proxy.")
    elif temp_key == "NONE":
        cav.append("No temperature data, so temperature is left out of the scores.")
    elif temp_key == "SST":
        cav.append("Water temperature is a model value, not a sensor at your spot.")
    if errors:
        cav.append("Some data requests failed and are left out of scoring: "
                   + "; ".join(f"{k}: {v}" for k, v in errors.items()))
    if mode != "Freshwater Mode" and not tide_info:
        cav.append("No NOAA tide predictions here, so tide comes from your manual setting.")
    if saved_err:
        cav.append(saved_err)
    elif not saved_catches:
        cav.append("No catches logged yet: spot scores use structure rules only.")
    if not saved_spots:
        cav.append("No saved or imported spots yet: add spots or import a file to get spot picks.")
    if thunder_hours:
        cav.append(f"Thunderstorms are in the model forecast for {thunder_hours} of the next 24 "
                   "hours. Check radar and stay off the water.")
    if best_note:
        cav.append(best_note)
    cav.extend(spot_notes)
    cav.append("This rates conditions, not guaranteed catch odds. Spot picks come from your own "
               "saved spots and catches.")

    # ---- headline ----
    top = species[0] if species else None
    pick = next((x for x in species if x["selected"]), None)
    head = []
    if pick:
        head.append(f"Best of your picks: {pick['name']} ({pick['label']}, ease {pick['ease']})")
        if top and top["name"] != pick["name"] and top["ease"] + top["bonus"] > pick["ease"] + pick["bonus"]:
            head.append(f"easiest overall: {top['name']} (ease {top['ease']})")
    elif top:
        head.append(f"Best bet: {top['name']} ({top['label']}, ease {top['ease']})")
    if best_lines and not best_lines[0].startswith(("Every", "No hour")):
        head.append("best window " + best_lines[0].split(":")[0])
    if spot_rows:
        head.append(f"top spot: {spot_rows[0]['name']} (score {spot_rows[0]['score']})")

    return {
        "title": "Daily fishing report", "when": when_text, "lat": lat, "lon": lon,
        "radius_nm": radius_nm, "mode": mode, "selected": selected,
        "headline": "; ".join(head) if head else "Not enough data for a recommendation.",
        "conditions": conditions, "expected": expected, "best_times": best_lines,
        "species": species, "spots": spot_rows, "structures": structures, "regional": regional,
        "caveats": cav,
        "pressure_note": (f"Pressure is {pr.lower()}; it is shown for context and is not part "
                          "of the structure scores." if pr else None),
    }


# ---------- exports ----------


def _blocks(rep: dict[str, Any]) -> list[tuple]:
    b: list[tuple] = [("h1", rep["title"]),
                      ("p", f"{rep['when']} · {rep['lat']:.4f}, {rep['lon']:.4f} · "
                            f"{rep['mode']} · {rep['radius_nm']:g} NM radius"),
                      ("p", "Selected species: " + (", ".join(rep["selected"]) or "none")),
                      ("p", "**" + rep["headline"] + "**"),
                      ("h2", "Conditions now"),
                      ("ul", [f"{k}: {v}" for k, v in rep["conditions"]])]
    if rep["expected"]:
        b += [("h2", "Expected today"), ("ul", rep["expected"])]
    b += [("h2", "Best times (next 24 h)"), ("ul", rep["best_times"] or ["Unavailable."]),
          ("h2", "1. Easiest species today")]
    for i, s in enumerate(rep["species"], start=1):
        t = s["tackle"]
        b += [("h3", f"{i}. {s['name']}: {s['label']} (ease {s['ease']})"),
              ("p", f"Feeding {s['feeding']}% ({s['feeding_label']}) · habitat "
                    f"{'unknown' if s['habitat'] is None else str(s['habitat']) + '%'} · "
                    f"confidence {s['confidence']}%. {s['history']}")]
        if s.get("local_note"):
            b.append(("p", "Texas coast: " + s["local_note"]))
        b += [("ul", s["why"]),
              ("p", f"Tackle ({'stained / windy' if s['stained'] else 'clear'}): {t['bait_lure']}; "
                    f"{t['color']}; {t['size_weight']}; {t['presentation']}.")]
    b.append(("h2", "2. Top saved and imported spots"))
    if not rep["spots"]:
        b.append(("p", "No saved spot or catch hotspot scores high enough for today's conditions."))
    for s in rep["spots"]:
        label = f" ({s['structure']})" if s["structure"] else ""
        b += [("h3", f"{s['rank']}. {s['name']}{label}: score {s['score']}"),
              ("p", f"{s['coords']} · {s['dm']} · {s['source'] or s['kind']}"),
              ("p", s["conditions"])]
        items = []
        if s["why"]:
            items.append("Why: " + "; ".join(s["why"]))
        if s["cons"]:
            items.append("Watch out: " + "; ".join(s["cons"]))
        if s["species"]:
            items.append("Caught here: " + ", ".join(s["species"]))
        if s["baits"]:
            items.append("Worked in similar conditions: " + "; ".join(s["baits"]))
        items += [f"Past catch: {x}" for x in s["past"]]
        if items:
            b.append(("ul", items))
    b.append(("h2", "3. Structure to look for today"))
    items = []
    for s in rep["structures"]:
        have = f"{s['saved']} saved" if s["saved"] else "none saved yet"
        items.append(f"{s['name']} (score {s['score']}, {have}): {'; '.join(s['why'])}; "
                     f"{s['water']}. Look for: {s['look']}")
    b.append(("ul", items or ["No structure ranking available."]))
    if rep.get("regional"):
        b += [("h3", "Also check on the Texas coast"),
              ("ul", [f"{n}: {w}" for n, w in rep["regional"]])]
    if rep["pressure_note"]:
        b.append(("p", rep["pressure_note"]))
    b += [("h2", "Data quality and caveats"), ("ul", rep["caveats"])]
    return b


def to_markdown(rep: dict[str, Any]) -> str:
    out: list[str] = []
    for blk in _blocks(rep):
        if blk[0] in ("h1", "h2", "h3"):
            out.append("#" * int(blk[0][1]) + " " + blk[1])
        elif blk[0] == "p":
            out.append(blk[1])
        else:
            out.append("\n".join(f"- {x}" for x in blk[1]))
    return "\n\n".join(out) + "\n"


def to_text(rep: dict[str, Any]) -> str:
    """Plain text: no markdown symbols, easy to paste into a text message or notes app."""
    out: list[str] = []
    for blk in _blocks(rep):
        kind = blk[0]
        if kind == "h1":
            out += [blk[1].upper(), "=" * len(blk[1])]
        elif kind == "h2":
            out += ["", blk[1].upper(), "-" * len(blk[1])]
        elif kind == "h3":
            out += ["", blk[1]]
        elif kind == "p":
            out.append(blk[1].replace("**", ""))
        else:
            out += [f"  * {x}" for x in blk[1]]
    return "\n".join(out) + "\n"


def _inline(text: str) -> str:
    parts = html.escape(text).split("**")
    return "".join(f"<strong>{p}</strong>" if i % 2 else p for i, p in enumerate(parts))


def to_html(rep: dict[str, Any]) -> str:
    body = []
    for blk in _blocks(rep):
        if blk[0] in ("h1", "h2", "h3"):
            body.append(f"<{blk[0]}>{html.escape(blk[1])}</{blk[0]}>")
        elif blk[0] == "p":
            body.append(f"<p>{_inline(blk[1])}</p>")
        else:
            body.append("<ul>" + "".join(f"<li>{html.escape(x)}</li>" for x in blk[1]) + "</ul>")
    css = ("body{font:15px/1.45 -apple-system,Segoe UI,Arial,sans-serif;max-width:780px;"
           "margin:24px auto;padding:0 16px;color:#111}h1{font-size:24px;margin:0 0 4px}"
           "h2{font-size:18px;border-bottom:2px solid #333;padding-bottom:3px;margin-top:26px}"
           "h3{font-size:15px;margin:14px 0 2px}p{margin:4px 0}ul{margin:4px 0 8px 18px;padding:0}"
           "li{margin:2px 0}h2,h3{break-after:avoid}li,p{break-inside:avoid}"
           "@media print{body{margin:0;max-width:none;font-size:12px}}")
    return (f"<!doctype html><html><head><meta charset='utf-8'><title>{html.escape(rep['title'])}"
            f"</title><style>{css}</style></head><body>{''.join(body)}</body></html>")


# ---------- page ----------


def render_daily_page(
    *, mode: str, fresh: bool, selected: list[str], all_names: list[str], lat: float,
    lon: float, radius_nm: float, base: dict[str, Any], cur: dict[str, Any], temp_key: str,
    temp_f: float | None, clarity: str, completeness: float, trends: dict[str, Any] | None,
    tide_info: dict[str, Any] | None, tide_state: str, val: dict[str, Any],
    errors: dict[str, str], hourly: dict[str, Any] | None, moon_phase: str,
    light_window: str, now_utc: datetime, tz: Any, saved_spots: list[dict[str, Any]],
    saved_catches: list[dict[str, Any]], saved_err: str | None, context_notes: list[str],
) -> None:
    st.markdown("### Daily report")
    ranked = score_species(
        all_names, lat=lat, lon=lon, radius_nm=radius_nm, base=base, temp_key=temp_key,
        clarity=clarity, completeness=completeness, notes=context_notes)
    order = list(ranked)

    profiles = {n: SPECIES_DB[n] for n in selected}
    try:
        recs, spot_notes = today.recommended_spots(
            saved_spots, saved_catches, cur, clarity=clarity, species=selected or None,
            profiles=profiles, center=(lat, lon), max_dist_nm=radius_nm, spot_limit=8)
    except Exception as e:
        recs, spot_notes = [], [f"Spot picks could not be computed ({type(e).__name__}: "
                                f"{str(e)[:120]})."]

    focus = SPECIES_DB[selected[0] if selected else order[0]]
    best_lines, thunder, best_note = _best_windows(
        focus, hourly, lat=lat, lon=lon, moon_phase=moon_phase, fresh=fresh,
        tide_info=tide_info, now_utc=now_utc, tz=tz)
    try:
        when_text = now_utc.astimezone(tz).strftime("%A, %B %d, %Y, %I:%M %p")
    except Exception:
        when_text = now_utc.strftime("%A, %B %d, %Y, %H:%M UTC")

    rep = build_report(
        mode=mode, selected=selected, ranked_species={n: ranked[n] for n in order},
        spots_recs=recs, spot_notes=spot_notes, saved_spots=saved_spots,
        saved_catches=saved_catches, saved_err=saved_err, cur=cur, clarity=clarity, lat=lat,
        lon=lon, radius_nm=radius_nm, val=val, trends=trends, tide_info=tide_info,
        tide_state=tide_state, temp_f=temp_f, temp_key=temp_key, moon_phase=moon_phase,
        light_window=light_window, errors=errors, best_lines=best_lines, best_note=best_note,
        thunder_hours=thunder, when_text=when_text, tz=tz)

    st.caption(f"{rep['when']} · {lat:.4f}, {lon:.4f} · {mode}")
    st.success(rep["headline"])

    cols = st.columns(4)
    for i, (k, v) in enumerate(rep["conditions"][:4]):
        cols[i].metric(k, v)
    cols = st.columns(3)
    for i, (k, v) in enumerate(rep["conditions"][4:]):
        cols[i].metric(k, v)
    if rep["expected"]:
        st.markdown("**Expected today**")
        for x in rep["expected"]:
            st.markdown(f"- {x}")
    st.markdown(f"**Best times (next 24 h, {focus.common_name}):**")
    for x in rep["best_times"] or ["Unavailable."]:
        st.markdown(f"- {x}")
    if thunder:
        st.warning(f"Thunderstorms are forecast for {thunder} of the next 24 hours. Those hours "
                   "are never recommended. Check radar and stay off the water.")

    st.markdown("---")
    st.markdown("#### 1. Easiest species today")
    for i, s in enumerate(rep["species"]):
        star = " ⭐ selected" if s["selected"] else ""
        with st.expander(f"{i + 1}. {s['name']}: {s['label']} (ease {s['ease']}){star}",
                         expanded=i < 3):
            a, b, c = st.columns(3)
            a.metric("Feeding", f"{s['feeding']}%", s["feeding_label"], delta_color="off")
            b.metric("Habitat fit", "Unknown" if s["habitat"] is None else f"{s['habitat']}%")
            c.metric("Confidence", f"{s['confidence']}%")
            st.caption(s["history"])
            if s.get("local_note"):
                st.markdown("**Texas coast:** " + s["local_note"])
            st.markdown("**Why**")
            for x in s["why"]:
                st.markdown(f"- {x}")
            t = s["tackle"]
            st.markdown("**Tackle** " + ("(stained / windy)" if s["stained"] else "(clear)"))
            st.markdown(f"- **Lure/bait:** {t['bait_lure']}\n- **Color:** {t['color']}\n"
                        f"- **Size/weight:** {t['size_weight']}\n- **Presentation:** {t['presentation']}")
            st.caption("Typical forage: " + ", ".join(s["forage"]) + " (species knowledge, not an observation).")

    st.markdown("---")
    st.markdown("#### 2. Top saved and imported spots")
    if not rep["spots"]:
        st.info("No saved spot or catch hotspot scores high enough for today's conditions "
                f"within {radius_nm:g} NM. " + " ".join(spot_notes))
    else:
        st.dataframe(
            [{"#": s["rank"], "Spot": s["name"], "Structure": s["structure"] or "catch history",
              "Source": s["source"], "Score": s["score"], "Latitude": round(s["lat"], 5),
              "Longitude": round(s["lon"], 5), "Lat / lon (deg-min)": s["dm"]}
             for s in rep["spots"]],
            width="stretch", hide_index=True)
        for s in rep["spots"]:
            with st.expander(f"#{s['rank']} {s['name']}: score {s['score']} · {s['coords']}"):
                st.markdown(f"**Coordinates:** {s['coords']} ({s['dm']})"
                            + (f" · edge faces {s['faces']}" if s["faces"] else ""))
                st.markdown(f"**Conditions:** {s['conditions']}")
                if s["why"]:
                    st.markdown("**Why it fits today:** " + "; ".join(s["why"]))
                if s["cons"]:
                    st.markdown("**Watch out:** " + "; ".join(s["cons"]))
                if s["species"]:
                    st.markdown("**Caught here:** " + ", ".join(s["species"]))
                if s["baits"]:
                    st.markdown("**Worked in similar conditions:** " + "; ".join(s["baits"]))
                for x in s["past"]:
                    st.markdown(f"- Past catch: {x}")
                if s["n_near"]:
                    st.caption(f"{s['n_near']} logged catches nearby, {s['n_similar']} in conditions like today's.")

    st.markdown("---")
    st.markdown("#### 3. Structure to look for today")
    for s in rep["structures"]:
        have = f"{s['saved']} saved" if s["saved"] else "none saved yet"
        st.markdown(f"**{s['name']}** · score {s['score']} · {have}")
        st.markdown(f"- Fits because: {'; '.join(s['why'])}; {s['water']}.")
        if s["cons"]:
            st.markdown(f"- Weaker on: {'; '.join(s['cons'])}")
        st.markdown(f"- Look for: {s['look']}")
    if rep["regional"]:
        st.markdown("**Also check on the Texas coast**")
        for n, w in rep["regional"]:
            st.markdown(f"- **{n}:** {w}")
    if rep["pressure_note"]:
        st.caption(rep["pressure_note"])

    st.markdown("---")
    st.markdown("#### Data quality and caveats")
    for x in rep["caveats"]:
        st.markdown(f"- {x}")

    st.markdown("---")
    st.markdown("#### Share or print")
    md, page, txt = to_markdown(rep), to_html(rep), to_text(rep)
    stamp = now_utc.strftime("%Y-%m-%d")
    d1, d2, d3 = st.columns(3)
    d1.download_button("Download plain text (.txt)", txt,
                       file_name=f"fishing-report-{stamp}.txt", mime="text/plain",
                       key="daily_dl_txt")
    d2.download_button("Download print-friendly page (.html)", page,
                       file_name=f"fishing-report-{stamp}.html", mime="text/html",
                       key="daily_dl_html")
    d3.download_button("Download as markdown (.md)", md,
                       file_name=f"fishing-report-{stamp}.md", mime="text/markdown",
                       key="daily_dl_md")
    st.caption("To print or save as PDF, open the downloaded .html file and use your browser's "
               "Print command. It is laid out for one narrow column.")
    with st.expander("Copy as text"):
        st.code(txt, language="text")
