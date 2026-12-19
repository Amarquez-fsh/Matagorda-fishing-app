"""Streamlit UI for the fishing intelligence prototype. Run: streamlit run app.py"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import math
from typing import Any

import requests
import streamlit as st
from streamlit_folium import st_folium
from streamlit_js_eval import get_geolocation

from fishing import catchlog, daily, net, today
from fishing.astro import moon_phase_name, suggest_light_window, suggest_tide_cycle, sun_summary
from fishing.catch_ui import render_action_buttons, render_catch_page
from fishing.constants import LIGHT_WINDOWS, MOON_PHASES, TIDE_CYCLES, WEATHER_PROVIDER
from fishing.coords import DEFAULT_COORDS, valid_coords as _valid_coords
from fishing.forecast import WINDOWS, best_times, hourly_feeding, window_summary
from fishing.formatting import fmt_duration, fmt_hour, fmt_local, fmt_or_unavail, viewer_tz
from fishing.geo import cardinal, offset_nm
from fishing.import_ui import render_import_page
from fishing.mapview import build_map
from fishing.models import Reading
from fishing.noaa import MAX_MEASURED_TEMP_NM, fetch_noaa, fetch_tide_events
from fishing.scoring import TEMP_SOURCE_LABEL
from fishing.species import SPECIES_DB
from fishing.weather import compute_trends, fetch_conditions, fetch_hourly, forecast_hours, trend_notes
from fishing.weekly import render_weekly_page
from fishing.zones import SALTWATER_ZONES, check_zone

st.set_page_config(
    page_title="Saltwater & Freshwater Fishing Intelligence",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Sidebar / page widget keys on the conditions page. Streamlit forgets a widget's value when
# the widget is not drawn (as on the catch-log page), so these are re-saved on every
# catch-log / import run.
_CONDITIONS_KEYS = (
    "lat", "lon", "mode", "species_Saltwater Mode", "species_Freshwater Mode", "zone",
    "force_salt", "place_query", "use_gps", "radius", "use_wt", "wt_val", "moon",
    "tide_input", "tide_state", "tide_cycle", "light_input", "light", "clarity",
    "show_zones", "fit_all_spots", "last_valid_coords",
    "zones_species", "forecast_species", "weekly_species",
)


# ------------------------------------------------------------------ coordinates
def _last_valid() -> tuple[float, float]:
    last = st.session_state.get("last_valid_coords")
    if isinstance(last, (tuple, list)) and len(last) == 2 and _valid_coords(last[0], last[1]):
        return float(last[0]), float(last[1])
    return DEFAULT_COORDS


def _prepare_coords_state() -> str | None:
    """Runs BEFORE the lat/lon widgets exist, the only moment their keys may be written.

    Applies a pending reset (set by a previous run that found bad coordinates), repairs
    stale/invalid values, and seeds defaults. Returns a notice when recovering."""
    ss = st.session_state
    ss["last_valid_coords"] = _last_valid()
    pending = bool(ss.pop("_reset_coords_pending", False))
    notice = ss.pop("_coords_notice", None)
    bad = None
    if "lat" in ss and "lon" in ss and not _valid_coords(ss["lat"], ss["lon"]):
        bad = (ss["lat"], ss["lon"])
    if pending or bad is not None or "lat" not in ss or "lon" not in ss:
        ss["lat"], ss["lon"] = ss["last_valid_coords"]
    if bad is not None:
        la, lo = ss["last_valid_coords"]
        return (f"({bad[0]}, {bad[1]}) is outside the usable range (poles, ±180° and "
                f"non-numbers are rejected). Showing the last valid area ({la:.4f}, {lo:.4f}).")
    if pending:
        return notice or "Coordinates were out of range, so the last valid area is shown."
    return None


def _pick_species(label: str, options: list[str], key: str) -> str:
    if st.session_state.get(key) not in options:
        st.session_state.pop(key, None)
    return st.selectbox(label, options, key=key)


# ------------------------------------------------------------------ helpers
def _organic_hash(seed: str) -> float:
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") / float(2**64)


def _organic_heat_points(
    *,
    spots: list[dict[str, Any]],
    center_lat: float,
    center_lon: float,
    radius_nm: float,
) -> list[list[float]]:
    pts: list[list[float]] = []
    for idx, sp in enumerate(spots):
        base_w = max(0.15, min(1.0, (sp["score"] / 100.0) ** 1.3))
        pts.append([sp["lat"], sp["lon"], round(base_w, 3)])

        pockets = 2 + int(_organic_hash(f"{idx}:{sp['lat']:.4f}:{sp['lon']:.4f}:p") * 3)
        for p in range(pockets):
            ang = _organic_hash(f"{idx}:{p}:ang:{center_lat:.3f}:{center_lon:.3f}") * 360.0
            dist = max(0.08, radius_nm * (0.03 + 0.14 * _organic_hash(f"{idx}:{p}:dist")))
            n_lat, n_lon = offset_nm(sp["lat"], sp["lon"], dist, ang)
            falloff = 0.45 + 0.5 * _organic_hash(f"{idx}:{p}:w")
            pts.append([n_lat, n_lon, round(max(0.12, min(1.0, base_w * falloff)), 3)])

    for c in range(18):
        ang = _organic_hash(f"drift:ang:{c}:{center_lat:.3f}:{center_lon:.3f}") * 360.0
        dist = max(0.15, radius_nm * math.sqrt(_organic_hash(f"drift:dist:{c}")))
        d_lat, d_lon = offset_nm(center_lat, center_lon, dist, ang)
        w = round(0.18 + 0.55 * _organic_hash(f"drift:w:{c}"), 3)
        pts.append([d_lat, d_lon, w])

    return pts


def data_quality_rows(
    readings: dict[str, Reading], extras: list[Reading]
) -> list[dict[str, Any]]:
    rows = []
    for r in list(readings.values()) + extras:
        rows.append(
            {
                "Variable": r.label,
                "Value": "Unavailable" if r.value is None and r.kind == "unavailable"
                else ("" if r.value is None else f"{r.value:g}"),
                "Unit / text": r.unit,
                "Type": r.kind,
                "Provider": r.provider,
                "Time (UTC)": r.timestamp or "",
                "Source lat": r.grid_lat,
                "Source lon": r.grid_lon,
                "Distance (NM)": r.distance_nm,
                "Note": r.note,
            }
        )
    return rows


def _num(v: float | None, fmt: str = ".0f") -> str:
    return "n/a" if v is None else format(v, fmt)


def _normalize_recs(raw: Any) -> tuple[list[dict[str, Any]], list[str]]:
    if isinstance(raw, tuple) and len(raw) == 2:
        recs_raw, notes_raw = raw
    else:
        recs_raw, notes_raw = raw, []
    notes = [str(n) for n in notes_raw] if isinstance(notes_raw, (list, tuple)) else []
    recs: list[dict[str, Any]] = []
    for item in (recs_raw or []):
        if not isinstance(item, dict):
            continue
        spot = item.get("spot") if isinstance(item.get("spot"), dict) else {}
        lat = item.get("lat", spot.get("lat"))
        lon = item.get("lon", spot.get("lon"))
        if not _valid_coords(lat, lon):
            continue
        recs.append(
            {
                **item,
                "lat": float(lat),
                "lon": float(lon),
                "name": item.get("name") or spot.get("name") or "Recommended spot",
                "score": item.get("score", 0),
                "structure": item.get("structure") or spot.get("structure") or "",
                "kind": item.get("kind") or "spot",
                "why": list(item.get("why") or []),
                "species": list(item.get("species") or []),
                "baits": list(item.get("baits") or []),
            }
        )
    return recs, notes


def forecast_section(
    *,
    profile: Any,
    hourly: dict[str, Any] | None,
    lat: float,
    lon: float,
    moon_phase: str,
    fresh: bool,
    tide_info: dict[str, Any] | None,
    tide_manual: bool,
    light_manual: bool,
    now_utc: datetime,
    tz: Any,
    tz_name: str,
    quiet: bool = False,
) -> None:
    """Next 3 / 6 / 12 hours: feeding outlook and best times. Reuses the hourly Open-Meteo
    series, the NOAA tide predictions and the computed sun position already fetched above."""
    st.subheader(f"Forecast: best fishing times for {profile.common_name}")
    if hourly is None:
        st.info("Hourly forecast data unavailable right now; the forecast view was skipped.")
        return
    try:
        hours = forecast_hours(hourly, now_utc, max(WINDOWS))
    except Exception as e:
        st.info(f"Forecast unavailable: {net.short_err(e)}")
        return
    if not hours:
        st.info("The hourly forecast has no hours after the current one.")
        return

    tide_events = None
    if not fresh:
        reason = "no NOAA tide predictions are available for this location"
        if tide_info:
            try:
                tide_events = fetch_tide_events(tide_info["station_id"], now_utc)
            except Exception as e:
                reason = f"NOAA tide predictions could not be loaded ({net.short_err(e)})"
        if tide_events is None and not quiet:
            st.info(
                f"Tide is left out of the forecast scores because {reason}. A manual tide "
                "choice describes right now only, so it is not projected onto later hours."
            )
    used = []
    if tide_events and tide_manual:
        used.append("NOAA tide predictions")
    if light_manual:
        used.append("the computed sun position")
    if used:
        st.caption(
            "Your manual tide/light selections describe right now only, so the forecast "
            f"hours use {' and '.join(used)} instead."
        )

    rows = hourly_feeding(
        profile, hours, lat=lat, lon=lon, moon_phase=moon_phase, tide_events=tide_events
    )

    tabs = st.tabs([f"Next {k} h" for k in WINDOWS])
    for tab, k in zip(tabs, WINDOWS):
        with tab:
            win = rows[:k]
            summ = window_summary(win)
            best = best_times(win)
            if summ["hours"] < k:
                st.info(f"Only {summ['hours']} forecast hours are available for this window.")

            f1, f2, f3, f4 = st.columns(4)
            f1.metric(f"Avg feeding (next {k} h)", f"{summ['avg_feeding']}% ({summ['avg_label']})")
            f2.metric(f"Peak feeding (next {k} h)", f"{summ['peak_feeding']}%")
            f3.metric(
                f"Max wind / gust (next {k} h)",
                f"{_num(summ['max_wind_mph'])} / {_num(summ['max_gust_mph'])} mph",
            )
            f4.metric(f"Rain (next {k} h)", fmt_or_unavail(summ["rain_in"], "in", ".2f"))

            if best["excluded_thunder"]:
                st.warning(
                    f"Thunderstorms are in the model forecast for {best['excluded_thunder']} "
                    f"of these {summ['hours']} hours. Those hours are never recommended. "
                    "Check radar and stay off the water."
                )
            st.markdown("**Best times**")
            if best["flat"]:
                st.markdown("- No hour stands out: every hour in this window scores about the same.")
            elif not best["ranges"]:
                st.markdown("- No hour in this window can be recommended.")
            for r in best["ranges"]:
                when = fmt_hour(r["start"], tz, now_utc)
                if r["hours"] > 1:
                    when += f" to {fmt_hour(r['end'], tz, now_utc)}"
                why = ", ".join(r["drivers"]) or "no single factor stands out"
                st.markdown(f"- **{when}**: feeding {r['peak']}% ({r['label']}); {why}")

            table = []
            for r in win:
                row: dict[str, Any] = {
                    "Time": fmt_hour(r["time"], tz, now_utc),
                    "Feeding (%)": r["feeding"],
                    "Rating": r["label"],
                }
                if not fresh:
                    row["Tide"] = r["tide_state"] or "n/a"
                row.update(
                    {
                        "Light": r["light_window"],
                        "Wind (mph)": "n/a" if r["wind_mph"] is None
                        else f"{r['wind_mph']:.0f}"
                        + (f" {cardinal(r['wind_dir_deg'])}" if r["wind_dir_deg"] is not None else ""),
                        "Gusts (mph)": None if r["gust_mph"] is None else round(r["gust_mph"]),
                        "Cloud (%)": None if r["cloud_pct"] is None else round(r["cloud_pct"]),
                        "Rain (in)": r["precip_in"],
                        "Pressure (hPa)": None if r["pressure_hpa"] is None
                        else round(r["pressure_hpa"], 1),
                        "Thunder": "n/a" if r["thunder"] is None else ("Yes" if r["thunder"] else ""),
                    }
                )
                table.append(row)
            st.dataframe(table, width="stretch", hide_index=True)

    tide_src = (
        f" Tides: NOAA predictions for {tide_info['station_name']} (#{tide_info['station_id']})."
        if tide_events and tide_info else ""
    )
    st.caption(
        "Each hour is scored by the same feeding heuristic as the 'Feeding' figure above, using "
        "the Open-Meteo hourly model forecast (wind, cloud, rain)." + tide_src +
        " Light comes from the computed sun position. Values are for the top of each hour, in "
        f"your browser time zone ({tz_name}). This rates conditions, not catch odds, and "
        "pressure, front and rain context stays out of the score, as above."
    )


def _load_saved() -> tuple[list[dict[str, Any]], list[dict[str, Any]], str | None]:
    """Marked spots (including imported ones) and logged catches, via the catch-log helpers.
    ALL valid spots are returned: the Search radius slider never filters what is drawn.
    A database problem returns empty lists plus a message instead of crashing the page."""
    try:
        spots = catchlog.list_spots() or []
        catches = catchlog.list_catches() or []
        valid_spots: list[dict[str, Any]] = []
        for s in spots:
            if not isinstance(s, dict) or not _valid_coords(s.get("lat"), s.get("lon")):
                continue
            valid_spots.append({**s, "lat": float(s["lat"]), "lon": float(s["lon"])})
        valid_catches = [
            {**c, "lat": float(c["lat"]), "lon": float(c["lon"])}
            for c in catches
            if isinstance(c, dict) and _valid_coords(c.get("lat"), c.get("lon"))
        ]
        return valid_spots, valid_catches, None
    except Exception as e:
        return [], [], f"Saved spots and catches could not be loaded ({net.short_err(e)})."


def _species_panel(profile: Any, summary: dict[str, Any], show_zones: bool) -> None:
    """Details for one species: scores, tackle, why, forage, structure."""
    st.caption(f"{profile.scientific_name} · {profile.category}")
    m1, m2, m3 = st.columns(3)
    hs = summary["habitat_suitability"]
    m1.metric("Habitat fit", "Unknown" if hs is None else f"{hs}%")
    m2.metric("Feeding", f"{summary['feeding_activity']}% ({summary['activity_label']})")
    m3.metric("Confidence", f"{summary['confidence']}%")
    st.caption(
        "Confidence reflects data availability and is capped at 60% until real habitat "
        "data is added."
    )
    if show_zones:
        top = summary["top"]
        st.markdown(
            f"**Top-scoring zone:** {top['cardinal']} of center, {top['dist_nm']} NM "
            f"({top['lat']:.4f}, {top['lon']:.4f}). Look for "
            f"{top['structure'].lower()}; typical depth about {top['depth_ft']} ft "
            "(species-range estimate, not a depth reading)."
        )
    st.markdown(
        "**Recommended tackle**" + (" (stained / windy)" if summary["is_stained"] else " (clear)")
    )
    t = summary["tackle"]
    st.markdown(
        f"- **Lure/bait:** {t['bait_lure']}\n"
        f"- **Color:** {t['color']}\n"
        f"- **Size/weight:** {t['size_weight']}\n"
        f"- **Presentation:** {t['presentation']}"
    )
    st.markdown("**Why**")
    for line in summary["why"]:
        st.markdown(f"- {line}")
    if summary["notes"]:
        st.markdown("**Context (not part of the score)**")
        for line in summary["notes"]:
            st.markdown(f"- {line}")
    st.markdown(f"**Typical forage for this species:** {', '.join(summary['forage'])}")
    st.caption("Forage is species knowledge, not an observation of bait at this location.")
    st.markdown(f"**Structure types it favors:** {', '.join(summary['structures'])}")


# ------------------------------------------------------------------ main
def main() -> None:
    page = st.sidebar.radio(
        "Page",
        ["Conditions & forecast", "Weekly forecast", "Daily report",
         "Catch log & learned spots", "Import spots"],
        key="page",
    )
    # Must run before ANY lat/lon widget is created on this run.
    coords_notice = _prepare_coords_state()

    if page.startswith("Catch") or page == "Import spots":
        for k in _CONDITIONS_KEYS:
            if k in st.session_state:
                st.session_state[k] = st.session_state[k]
        if page == "Import spots":
            render_import_page()
        else:
            render_catch_page()
        return
    weekly = page == "Weekly forecast"
    report = page == "Daily report"

    st.title("Saltwater & Freshwater Fishing Intelligence")
    st.caption(
        "Prototype. Weather and ocean model values come from Open-Meteo. Tides, buoy "
        "readings and station water temperatures come from NOAA. Spot locations are "
        "condition-scored search zones, not surveyed fish locations or habitat."
    )
    render_action_buttons()

    sb = st.sidebar
    sb.header("Setup")

    mode = sb.radio("Mode", ["Saltwater Mode", "Freshwater Mode"], key="mode")
    fresh = mode == "Freshwater Mode"
    species_names = [
        n for n, p in SPECIES_DB.items() if (p.category == "Freshwater") == fresh
    ]

    # Multi-select that survives mode switches and page switches. The widget has no
    # `default`; its state is seeded here (before it exists) from a per-mode shadow copy.
    skey = f"species_{mode}"
    shadow = st.session_state.setdefault("_species_saved", {})
    if skey not in st.session_state:
        keep = [n for n in shadow.get(mode, []) if n in species_names]
        st.session_state[skey] = keep or species_names[:1]
    else:
        st.session_state[skey] = [n for n in st.session_state[skey] if n in species_names]
    selected = sb.multiselect("Target species (pick one or more)", species_names, key=skey)
    if selected:
        shadow[mode] = list(selected)
    else:
        sb.warning(f"Pick at least one species. Showing {species_names[0]} for now.")
        selected = species_names[:1]
    species_name = selected[0]
    profile = SPECIES_DB[species_name]

    saltwater_zone = "Bay / Inshore"
    force_salt = False
    if not fresh:
        saltwater_zone = sb.selectbox("Water type", SALTWATER_ZONES, key="zone")
        force_salt = sb.checkbox("Treat as saltwater anyway", key="force_salt")

    sb.subheader("Location")
    place_query = sb.text_input(
        "City, port, or area",
        placeholder="e.g. Matagorda, Port Aransas, Galveston",
        key="place_query",
    )
    if sb.button("Set location", key="set_location") and place_query.strip():
        try:
            resp = requests.get(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={
                    "name": place_query.strip(),
                    "count": 5,
                    "language": "en",
                    "format": "json",
                },
                timeout=10,
            )
            resp.raise_for_status()
            results = (resp.json() or {}).get("results") or []
            if results and _valid_coords(results[0].get("latitude"), results[0].get("longitude")):
                best = results[0]
                # Legal: the lat/lon widgets have not been created yet on this run.
                st.session_state["lat"] = float(best["latitude"])
                st.session_state["lon"] = float(best["longitude"])
                st.session_state["last_valid_coords"] = (
                    float(best["latitude"]), float(best["longitude"]))
                sb.success(
                    f"Set to {best.get('name')}"
                    + (f", {best.get('admin1')}" if best.get("admin1") else "")
                    + f" ({best['latitude']:.4f}, {best['longitude']:.4f})"
                )
            else:
                sb.warning("No matching city, port, or area found.")
        except Exception as e:
            sb.warning(f"Location lookup failed: {net.short_err(e)}")
    if sb.checkbox("Use my GPS location", key="use_gps"):
        loc = get_geolocation()
        coords = (loc or {}).get("coords") if isinstance(loc, dict) else None
        if coords and _valid_coords(coords.get("latitude"), coords.get("longitude")):
            st.session_state["lat"] = float(coords["latitude"])
            st.session_state["lon"] = float(coords["longitude"])
            st.session_state["last_valid_coords"] = (
                float(coords["latitude"]), float(coords["longitude"]))
        else:
            sb.info("Waiting for browser location permission...")
    lat = sb.number_input("Latitude", min_value=-90.0, max_value=90.0, key="lat",
                          format="%.4f", step=0.01)
    lon = sb.number_input("Longitude", min_value=-180.0, max_value=180.0, key="lon",
                          format="%.4f", step=0.01)
    radius_nm = sb.slider("Search radius (NM)", 0.5, 25.0, 5.0, 0.5, key="radius",
                          help="Sets how far today's recommendations reach. Every saved and "
                               "imported spot is always drawn on the map.")

    # Bad coordinates are NEVER written back to lat/lon here (the widgets exist now).
    # Flag the reset, and apply it at the top of the next run.
    if not _valid_coords(lat, lon):
        st.session_state["_reset_coords_pending"] = True
        st.session_state["_coords_notice"] = (
            f"({lat}, {lon}) is outside the usable range (poles, ±180° and non-numbers are "
            "rejected). Showing the last valid area.")
        st.rerun()
    st.session_state["last_valid_coords"] = (float(lat), float(lon))
    active_lat, active_lon = float(lat), float(lon)
    using_fallback_coords = coords_notice is not None
    if coords_notice:
        sb.warning(coords_notice)

    show_zones = sb.checkbox(
        "Show estimated search zones (experimental)", value=False, key="show_zones",
        help="Auto-generated from weather and tide only. They are NOT spots you saved.",
    )

    sb.subheader("Water temperature")
    use_wt = sb.checkbox("I know the water temperature", key="use_wt")
    wt_val = sb.number_input("Water temp (°F)", 30.0, 100.0, 70.0, 0.5, key="wt_val") if use_wt else None

    sb.subheader("Tide & light")
    now_utc = datetime.now(timezone.utc)
    moon_default = moon_phase_name(now_utc)
    moon_phase = sb.selectbox(
        "Moon phase", MOON_PHASES, index=MOON_PHASES.index(moon_default), key="moon"
    )
    tide_input = "Manual"
    tide_state_manual, tide_cycle_manual = "Slack", "Transitional"
    if not fresh:
        tide_input = sb.radio(
            "Tide input", ["Auto (NOAA predictions)", "Manual"], key="tide_input"
        )
        tide_state_manual = sb.selectbox(
            "Tide state (manual)", ["Incoming", "Outgoing", "Slack"], key="tide_state"
        )
        tide_cycle_manual = sb.selectbox(
            "Tide cycle (manual)",
            TIDE_CYCLES,
            index=TIDE_CYCLES.index(suggest_tide_cycle(moon_phase)),
            key="tide_cycle",
        )
    light_input = sb.radio("Light input", ["Auto (sun position)", "Manual"], key="light_input")
    light_manual = sb.selectbox(
        "Light window (manual)",
        LIGHT_WINDOWS,
        index=LIGHT_WINDOWS.index(suggest_light_window(active_lon)),
        key="light",
    )
    clarity_level = sb.selectbox("Water clarity", ["Clear", "Stained / Choppy"], key="clarity")
    sb.caption(
        "Moon phase and sun position are computed. Clarity is your input. In Auto mode "
        "tides come from NOAA predictions and the light window from the sun's position; "
        "the manual boxes are used only in Manual mode or if Auto is unavailable."
    )

    readings, errors = fetch_conditions(active_lat, active_lon)
    zone = check_zone(active_lat, active_lon, mode, saltwater_zone, force_salt)

    tide_info: dict[str, Any] | None = None
    if not fresh and zone["ok"]:
        noaa_readings, tide_info, noaa_errors = fetch_noaa(active_lat, active_lon, now_utc)
        readings.update(noaa_readings)
        errors.update(noaa_errors)
    val = {k: r.value for k, r in readings.items()}

    sun = sun_summary(active_lat, active_lon, now_utc)
    tz, tz_name = viewer_tz()
    trends: dict[str, Any] | None = None
    hourly: dict[str, Any] | None = None
    try:
        hourly = fetch_hourly(active_lat, active_lon)
        trends = compute_trends(hourly, now_utc)
    except Exception as e:
        errors["weather-trends"] = net.short_err(e)
    if light_input.startswith("Auto"):
        light_window, light_kind = sun["window"], "computed"
    else:
        light_window, light_kind = light_manual, "user-entered"

    def _suppress(k: str, v: Any) -> bool:
        low_k, low_v = str(k).lower(), str(v).lower()
        if low_k.startswith("marine-") and (using_fallback_coords or "400" in low_v):
            return True  # marine API has no grid cell here; values already show Unavailable
        if using_fallback_coords and ("noaa" in low_k or "tide" in low_k
                                      or "noaa" in low_v or "tide" in low_v):
            return True
        return False

    visible_errors = {k: v for k, v in errors.items() if not _suppress(k, v)}
    if visible_errors:
        st.warning(
            "Some data requests failed or returned nothing. Affected values are shown as "
            "'Unavailable' and left out of scoring (not replaced with defaults): "
            + "; ".join(f"{k}: {v}" for k, v in visible_errors.items())
        )

    tide_source_note = ""
    if fresh:
        tide_state, tide_cycle = "N/A", "N/A"
    elif tide_input.startswith("Auto") and tide_info:
        tide_state, tide_cycle = tide_info["state"], tide_info["cycle"]
        tide_source_note = "NOAA prediction"
    else:
        tide_state, tide_cycle = tide_state_manual, tide_cycle_manual
        tide_source_note = "your manual selection"
        if tide_input.startswith("Auto") and not using_fallback_coords:
            st.caption("NOAA tide predictions unavailable for this location; using manual tide fallback.")

    measured = [
        readings[k]
        for k in ("coops_wtmp_f", "buoy_wtmp_f")
        if k in readings and readings[k].value is not None
    ]
    measured.sort(key=lambda r: r.distance_nm if r.distance_nm is not None else 1e9)
    if use_wt and wt_val is not None:
        temp_f, temp_key, temp_note = float(wt_val), "USER", "Entered by you"
    elif not fresh and measured and (measured[0].distance_nm or 0) <= MAX_MEASURED_TEMP_NM:
        temp_f, temp_key = float(measured[0].value), "MEAS"  # type: ignore[arg-type]
        temp_note = measured[0].note
    elif not fresh and val.get("sst_f") is not None:
        temp_f, temp_key, temp_note = float(val["sst_f"]), "SST", "Model grid cell"
    elif val.get("air_temp_f") is not None:
        temp_f, temp_key, temp_note = float(val["air_temp_f"]), "AIR", "Air temperature proxy"
    else:
        temp_f, temp_key, temp_note = None, "NONE", ""

    key_vars = ["wind_speed_mph", "wind_dir_deg", "wind_gusts_mph", "cloud_cover_pct",
                "precip_in", "pressure_hpa"]
    if not fresh:
        key_vars += ["wave_height_m", "ocean_current_kts", "sst_f"]
    completeness = sum(val.get(k) is not None for k in key_vars) / len(key_vars)
    base = dict(
        zone_type=zone["zone"],
        temp_f=temp_f,
        wind_mph=val["wind_speed_mph"],
        gusts_mph=val["wind_gusts_mph"],
        wind_dir=val["wind_dir_deg"],
        cloud_pct=val["cloud_cover_pct"],
        precip_in=val["precip_in"],
        pressure_hpa=val["pressure_hpa"],
        tide_state=tide_state,
        tide_cycle=tide_cycle,
        moon_phase=moon_phase,
        light_window=light_window,
    )
    saved_spots, saved_catches, saved_err = _load_saved()
    cur_now = today.current_conditions(
        water_temp_f=temp_f,
        air_temp_f=val["air_temp_f"],
        wind_mph=val["wind_speed_mph"],
        wind_dir_deg=val["wind_dir_deg"],
        pressure_d3=trends["pressure_d3"] if trends else None,
        cloud_pct=val["cloud_cover_pct"],
        tide_state=None if fresh else tide_state,
        tide_cycle=None if fresh else tide_cycle,
        light_window=light_window,
    )

    if weekly:
        getattr(st, zone["level"] if zone["level"] in ("success", "warning", "info") else "info")(
            zone["msg"]
        )
        if not zone["ok"]:
            st.stop()
        wk_profile = profile
        if len(selected) > 1:
            wk_name = _pick_species("Species for the feeding scores", selected, "weekly_species")
            wk_profile = SPECIES_DB[wk_name]
        render_weekly_page(
            profile=wk_profile,
            hourly=hourly,
            lat=active_lat,
            lon=active_lon,
            moon_phase=moon_phase,
            fresh=fresh,
            tide_info=tide_info,
            now_utc=now_utc,
            tz=tz,
            tz_name=tz_name,
        )
        return

    if report:
        getattr(st, zone["level"] if zone["level"] in ("success", "warning", "info") else "info")(
            zone["msg"]
        )
        if not zone["ok"]:
            st.stop()
        daily.render_daily_page(
            mode=mode, fresh=fresh, selected=selected, all_names=species_names,
            lat=active_lat, lon=active_lon, radius_nm=float(radius_nm), base=base,
            cur=cur_now, temp_key=temp_key, temp_f=temp_f, clarity=clarity_level,
            completeness=completeness, trends=trends, tide_info=tide_info,
            tide_state=tide_state, val=val, errors=visible_errors, hourly=hourly,
            moon_phase=moon_phase, light_window=light_window, now_utc=now_utc, tz=tz,
            saved_spots=saved_spots, saved_catches=saved_catches, saved_err=saved_err,
            context_notes=trend_notes(trends) if trends else [],
        )
        return

    st.subheader("Current conditions")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Air temp", fmt_or_unavail(val["air_temp_f"], "°F", ".0f"))
    wind_txt = (
        "Unavailable"
        if val["wind_speed_mph"] is None
        else f"{val['wind_speed_mph']:.0f} mph"
        + (f" {cardinal(val['wind_dir_deg'])}" if val["wind_dir_deg"] is not None else "")
    )
    c2.metric("Wind", wind_txt)
    c3.metric("Gusts", fmt_or_unavail(val["wind_gusts_mph"], "mph", ".0f"))
    c4.metric("Pressure", fmt_or_unavail(val["pressure_hpa"], "hPa", ".0f"))
    c5, c6, c7, c8 = st.columns(4)
    c5.metric("Cloud cover", fmt_or_unavail(val["cloud_cover_pct"], "%", ".0f"))
    c6.metric("Precip", fmt_or_unavail(val["precip_in"], "in", ".2f"))
    c7.metric("Sea surface temp (model)", fmt_or_unavail(val["sst_f"], "°F", ".0f"))
    c8.metric("Wave height (model)", fmt_or_unavail(val["wave_height_m"], "m"))

    getattr(st, zone["level"] if zone["level"] in ("success", "warning", "info") else "info")(
        zone["msg"]
    )
    if not zone["ok"]:
        st.stop()

    st.subheader("Light")
    l1, l2, l3, l4 = st.columns(4)
    l1.metric("Light window", light_window)
    l2.metric("Sun angle", f"{sun['elevation_deg']:.0f}°")
    ns, nd = sun["next_sunrise"], sun["next_civil_dawn"]
    nss, ndu = sun["next_sunset"], sun["next_civil_dusk"]
    l3.metric("Next sunrise", fmt_local(ns, tz),
              None if ns is None else f"first light {fmt_local(nd, tz)}", delta_color="off")
    l4.metric("Next sunset", fmt_local(nss, tz),
              None if nss is None else f"last light {fmt_local(ndu, tz)}", delta_color="off")
    uv = trends["uv_index"] if trends else None
    vis = trends["visibility_mi"] if trends else None
    cl = val["cloud_cover_pct"]
    st.caption(
        f"Times shown in your browser time zone ({tz_name}). Sun position is computed from "
        f"date, time and location. Moon: {moon_phase}. "
        f"UV index: {'n/a' if uv is None else f'{uv:.0f}'}; visibility: "
        f"{'n/a' if vis is None else f'{vis:g} mi'}; cloud cover: "
        f"{'n/a' if cl is None else f'{cl:.0f}%'} (model values)."
    )

    st.subheader("Weather trends and outlook")
    if trends is None:
        st.info("Hourly trend data unavailable right now; trend analysis was skipped.")
    else:
        w1, w2, w3, w4 = st.columns(4)
        d3 = trends["pressure_d3"]
        w1.metric("Pressure trend", trends["pressure_label"],
                  None if d3 is None else f"{d3:+.1f} hPa / 3 h", delta_color="off")
        w2.metric("Wind steadiness (6 h)", trends["wind_steadiness"],
                  None if trends["wind_shift_past6"] is None
                  else f"{trends['wind_shift_past6']}° shift", delta_color="off")
        w3.metric("Rain past 24 h / 72 h",
                  f"{fmt_or_unavail(trends['rain_24h'], 'in', '.2f')} / "
                  f"{fmt_or_unavail(trends['rain_72h'], 'in', '.2f')}")
        o12 = trends["outlook"][12]
        w4.metric("Rain next 12 h", fmt_or_unavail(o12["rain_in"], "in", ".2f"))
        st.dataframe(
            [
                {
                    "Window": f"Next {k} h",
                    "Max wind (mph)": o["max_wind_mph"],
                    "Max gust (mph)": o["max_gust_mph"],
                    "Rain (in)": o["rain_in"],
                    "Pressure change (hPa)": o["pressure_change_hpa"],
                    "Temp change (°F)": o["temp_change_f"],
                }
                for k, o in trends["outlook"].items()
            ],
            width="stretch",
            hide_index=True,
        )
        st.caption(
            "Past hours are model analysis and future hours are model forecast (Open-Meteo), "
            f"valid {trends['valid_time']:%Y-%m-%d %H:%M} UTC. Front detection is a simple "
            "heuristic, not a forecaster's analysis."
        )

    if not fresh:
        st.subheader("Tides and measured water data (NOAA)")
        t1, t2, t3, t4 = st.columns(4)
        if tide_info:
            t1.metric("Tide stage", tide_info["state"])
            t2.metric(
                f"Next {tide_info['next_type'].lower()} tide",
                f"in {fmt_duration(tide_info['mins_to_next'])}",
                f"around {fmt_local(tide_info['next_time'], tz)}",
                delta_color="off",
            )
            t3.metric("Tide range", f"{tide_info['range_ft']:.1f} ft")
            t4.metric("Cycle (vs next 2 wks)", tide_info["cycle"].replace(" Tide", ""))
            st.caption(
                f"Predictions for {tide_info['station_name']} (#{tide_info['station_id']}), "
                f"{tide_info['distance_nm']:.0f} NM away. Tide stage is from predicted "
                "water level; current in passes and channels can turn later than the water "
                "level does. Spring/neap compares this tide's range with the next ~2 weeks."
            )
        else:
            t1.metric("Tide stage", "Unavailable")
            if not using_fallback_coords:
                st.caption("No NOAA tide prediction available for this location right now.")
        mr1, mr2, mr3 = st.columns(3)
        for col, key, unit, fmt in (
            (mr1, "coops_wtmp_f", "°F", ".0f"),
            (mr2, "buoy_wtmp_f", "°F", ".0f"),
            (mr3, "buoy_wvht_m", "m", ".1f"),
        ):
            r = readings.get(key)
            label = {"coops_wtmp_f": "Water temp (tide station)",
                     "buoy_wtmp_f": "Water temp (buoy)",
                     "buoy_wvht_m": "Wave height (buoy)"}[key]
            col.metric(label, fmt_or_unavail(r.value if r else None, unit, fmt))
            if r and r.value is not None:
                col.caption(r.note)

    kind_for = {"USER": "user-entered", "MEAS": "measured", "SST": "modeled",
                "AIR": "estimated", "NONE": "unavailable"}
    extras = [
        Reading("Moon phase", None, moon_phase, "computed", "Mean synodic-month formula",
                note="Astronomical approximation"),
        Reading("Light window", None, light_window, light_kind,
                "Solar-position calculation" if light_kind == "computed" else "You",
                note="From sun elevation and time vs. solar noon" if light_kind == "computed"
                else "Your manual selection"),
        Reading("Sun elevation", sun["elevation_deg"], "°", "computed",
                "NOAA solar-calculator equations", timestamp=f"{now_utc:%Y-%m-%d %H:%M} UTC",
                grid_lat=active_lat, grid_lon=active_lon),
        Reading("Water clarity", None, clarity_level, "user-entered", "You"),
        Reading("Water temperature used in scoring", temp_f, "°F", kind_for[temp_key],
                "You" if temp_key == "USER" else "see note",
                note=f"{TEMP_SOURCE_LABEL[temp_key]}. {temp_note}"),
    ]
    if not fresh:
        if tide_source_note == "NOAA prediction" and tide_info:
            prov = (f"NOAA CO-OPS predictions, {tide_info['station_name']} "
                    f"(#{tide_info['station_id']})")
            extras += [
                Reading("Tide stage", None, tide_state, "forecast", prov,
                        distance_nm=tide_info["distance_nm"],
                        note="Derived from predicted high/low times"),
                Reading("Tide cycle", None, tide_cycle, "forecast", prov,
                        distance_nm=tide_info["distance_nm"],
                        note=f"Range {tide_info['range_ft']} ft vs "
                             f"{tide_info['mean_range_ft']} ft mean (ratio {tide_info['ratio']})"),
            ]
        else:
            extras += [
                Reading("Tide stage", None, tide_state, "user-entered", "You"),
                Reading("Tide cycle", None, tide_cycle, "user-entered", "You"),
            ]
    if trends:
        t_ts = f"{trends['valid_time']:%Y-%m-%d %H:%M} UTC"
        for label, value, unit, kind in (
            ("Pressure change, past 3 h", trends["pressure_d3"], "hPa", "modeled"),
            ("Pressure change, past 24 h", trends["pressure_d24"], "hPa", "modeled"),
            ("Pressure change, next 6 h", trends["pressure_f6"], "hPa", "forecast"),
            ("Rain, past 24 h", trends["rain_24h"], "in", "modeled"),
            ("Rain, past 48 h", trends["rain_48h"], "in", "modeled"),
            ("Rain, past 72 h", trends["rain_72h"], "in", "modeled"),
            ("Rain, next 12 h", trends["outlook"][12]["rain_in"], "in", "forecast"),
            ("Wind direction steadiness (0-1)", trends["wind_r"], "", "computed"),
            ("UV index", trends["uv_index"], "", "modeled"),
            ("Solar radiation", trends["solar_wm2"], "W/m2", "modeled"),
            ("Visibility", trends["visibility_mi"], "mi", "modeled"),
        ):
            extras.append(Reading(label, value, unit, kind if value is not None else "unavailable",
                                  WEATHER_PROVIDER, timestamp=t_ts,
                                  grid_lat=active_lat, grid_lon=active_lon))
    with st.expander("Data quality: where every value comes from"):
        st.dataframe(data_quality_rows(readings, extras), width="stretch", hide_index=True)
        st.caption(
            "'measured' = reading from a real station/buoy (distance shown). 'modeled' = "
            "output of a weather/ocean model at the grid cell shown, not a sensor at your "
            "spot. 'forecast' = NOAA prediction. 'user-entered', 'computed' and "
            "'estimated' are labeled as such."
        )

    scored = daily.score_species(
        selected, lat=active_lat, lon=active_lon, radius_nm=float(radius_nm), base=base,
        temp_key=temp_key, clarity=clarity_level, completeness=completeness,
        notes=trend_notes(trends) if trends else [],
    )
    for n in selected:
        sm = scored[n]["summary"]
        if not sm["zone_ok"]:
            pr = SPECIES_DB[n]
            st.warning(
                f"{pr.common_name} is mainly a {pr.category.lower()} species, which "
                f"is a poor match for '{zone['zone']}'. Scores are reduced. Change the water "
                "type if that is wrong."
            )

    try:
        raw_recs = today.recommended_spots(
            saved_spots,
            saved_catches,
            cur_now,
            clarity=clarity_level,
            species=selected,
            profiles={n: SPECIES_DB[n] for n in selected},
            center=(active_lat, active_lon),
            max_dist_nm=float(radius_nm),
        )
        recs, rec_notes = _normalize_recs(raw_recs)
    except Exception as e:
        recs, rec_notes = [], [
            f"Recommended spots could not be computed ({type(e).__name__}: {str(e)[:120]})."
        ]

    left, right = st.columns([3, 2])

    with left:
        zone_species = species_name
        if show_zones:
            if len(selected) > 1:
                zone_species = _pick_species("Search zones for", selected, "zones_species")
            st.subheader(f"Spots and estimated search zones: {SPECIES_DB[zone_species].common_name}")
        else:
            st.subheader("Saved spots and today's recommended spots")
        zs = scored[zone_species]["summary"]
        heat_points = _organic_heat_points(
            spots=scored[zone_species]["spots"],
            center_lat=active_lat, center_lon=active_lon, radius_nm=float(radius_nm),
        ) if show_zones else []
        fit_all = st.checkbox(
            "Zoom out to show every saved spot", key="fit_all_spots",
            help="Every saved and imported spot is always on the map. Turn this on to zoom out "
                 "so spots outside the starting view are visible without panning.",
        )

        # Rebuild the Folium map only when its CONTENT changes, so zoom and pan survive
        # unrelated reruns (sidebar widgets, forecast tabs, etc.).
        sig = hashlib.sha1(repr((
            round(active_lat, 4), round(active_lon, 4), bool(fit_all),
            [(s.get("id"), round(s["lat"], 5), round(s["lon"], 5)) for s in saved_spots],
            [c.get("id") for c in saved_catches],
            [(round(r["lat"], 5), round(r["lon"], 5), r["score"]) for r in recs],
            [(round(z["lat"], 4), round(z["lon"], 4), z["score"]) for z in zs["ranked"][:5]]
            if show_zones else None,
            hashlib.sha1(repr(heat_points).encode()).hexdigest() if show_zones else None,
        )).encode()).hexdigest()
        cached = st.session_state.get("_main_map")
        if cached and cached[0] == sig:
            fmap = cached[1]
        else:
            try:
                fmap = build_map(
                    lat=active_lat,
                    lon=active_lon,
                    radius_nm=float(radius_nm),
                    heat_points=heat_points,
                    top_spots=zs["ranked"] if show_zones else [],
                    marked_spots=saved_spots,  # ALL spots, independent of the radius slider
                    catches=saved_catches,
                    recommended=recs,
                    fit_all=fit_all,
                )
            except Exception as e:
                st.warning(f"Map render fallback ({type(e).__name__}: {str(e)[:120]}).")
                fmap = build_map(lat=active_lat, lon=active_lon)
            st.session_state["_main_map"] = (sig, fmap)

        st_folium(fmap, height=560, use_container_width=True, key="cond_main_map",
                  returned_objects=[])
        if saved_err:
            st.warning(saved_err)
        cap = [
            f"Small gray dots are your {len(saved_spots)} saved and imported spots "
            f"(background, all shown). Larger amber dots are today's {len(recs)} recommended "
            f"spots within {radius_nm:g} NM of the map center (the Search radius slider sets "
            "how far recommendations reach), scored from structure type, today's weather and "
            f"tide, your catch history and the species you picked ({', '.join(selected)})."
        ]
        if show_zones:
            cap.append("Orange markers are the experimental top 5 condition zones; the heat map "
                       "(layer menu) is not surveyed structure or fish.")
        st.caption(" ".join(cap))
        if not recs:
            st.info("No recommended spots for today. " + " ".join(rec_notes)
                    if rec_notes else "No recommended spots qualify for today's conditions.")
        elif rec_notes:
            st.caption(" ".join(rec_notes))
        if recs:
            with st.expander("Why these spots today"):
                for i, r in enumerate(recs, start=1):
                    st.markdown(
                        f"**#{i} {r['name']}** · score {r['score']}"
                        + (f" · {r['structure']}" if r["structure"] else " · from catch history")
                    )
                    if r["why"]:
                        st.markdown("- Why: " + "; ".join(r["why"]))
                    if r["species"]:
                        st.markdown("- Caught here: " + ", ".join(r["species"]))
                    if r["baits"]:
                        st.markdown("- Worked in similar conditions: " + "; ".join(r["baits"]))

    with right:
        if len(selected) == 1:
            st.subheader(profile.common_name)
            _species_panel(profile, scored[species_name]["summary"], show_zones)
        else:
            st.subheader("Selected species")
            tabs = st.tabs([SPECIES_DB[n].common_name for n in selected])
            for tab, n in zip(tabs, selected):
                with tab:
                    _species_panel(SPECIES_DB[n], scored[n]["summary"], show_zones)

    if show_zones:
        st.subheader(f"Top 5 search zones: {SPECIES_DB[zone_species].common_name}")
        st.dataframe(
            [
                {
                    "Rank": i,
                    "Score": sp["score"],
                    "Structure type to look for": sp["structure"],
                    "Direction": sp["cardinal"],
                    "Distance (NM)": sp["dist_nm"],
                    "Typical depth (ft)": sp["depth_ft"],
                    "Lat": sp["lat"],
                    "Lon": sp["lon"],
                }
                for i, sp in enumerate(zs["ranked"], start=1)
            ],
            width="stretch",
            hide_index=True,
        )

    fc_profile = profile
    if len(selected) > 1:
        fc_profile = SPECIES_DB[_pick_species("Forecast for", selected, "forecast_species")]
    forecast_section(
        profile=fc_profile,
        hourly=hourly,
        lat=active_lat,
        lon=active_lon,
        moon_phase=moon_phase,
        fresh=fresh,
        tide_info=tide_info,
        tide_manual=not fresh and tide_input.startswith("Manual"),
        light_manual=not light_input.startswith("Auto"),
        now_utc=now_utc,
        tz=tz,
        tz_name=tz_name,
        quiet=using_fallback_coords,
    )


main()
