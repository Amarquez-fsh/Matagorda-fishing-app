"""Streamlit UI for the fishing intelligence prototype. Run: streamlit run app.py"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import inspect
import math
from typing import Any

import requests
import streamlit as st
from streamlit_folium import st_folium
from streamlit_js_eval import get_geolocation

from fishing import catchlog, daily, net, today
from fishing.astro import moon_phase_name, suggest_light_window, suggest_tide_cycle, sun_summary
from fishing.catch_ui import render_action_buttons, render_catch_page, render_saved_map
from fishing.constants import DEFAULT_LAT, DEFAULT_LON, LIGHT_WINDOWS, MOON_PHASES, TIDE_CYCLES, WEATHER_PROVIDER
from fishing.forecast import WINDOWS, best_times, hourly_feeding, window_summary
from fishing.formatting import fmt_duration, fmt_hour, fmt_local, fmt_or_unavail, viewer_tz
from fishing.geo import cardinal, norm_deg, offset_nm
from fishing.import_ui import render_import_page
from fishing.mapview import build_map
from fishing.models import Reading
from fishing.noaa import MAX_MEASURED_TEMP_NM, fetch_noaa, fetch_tide_events
from fishing.scoring import TEMP_SOURCE_LABEL, generate_all_candidate_spots, summarize_species
from fishing.species import SPECIES_DB
from fishing.weather import compute_trends, fetch_conditions, fetch_hourly, forecast_hours, trend_notes
from fishing.weekly import render_weekly_page
from fishing.zones import SALTWATER_ZONES, check_zone

st.set_page_config(
    page_title="Saltwater & Freshwater Fishing Intelligence",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Sidebar widget keys on the conditions page. Streamlit forgets a widget's value when the
# widget is not drawn (as on the catch-log page), so these are re-saved on every catch-log run.
_CONDITIONS_KEYS = (
    "lat", "lon", "mode", "species_Saltwater Mode", "species_Freshwater Mode", "zone",
    "force_salt", "place_query", "use_gps", "radius", "use_wt", "wt_val", "moon",
    "tide_input", "tide_state", "tide_cycle", "light_input", "light", "clarity",
    "show_zones", "fit_all_spots", "last_valid_coords",
)


def _valid_coords(lat_v: Any, lon_v: Any) -> bool:
    try:
        la, lo = float(lat_v), float(lon_v)
    except (TypeError, ValueError):
        return False
    if not (math.isfinite(la) and math.isfinite(lo)):
        return False
    if not (-90.0 <= la <= 90.0 and -180.0 <= lo <= 180.0):
        return False
    if abs(la) >= 89.9 or abs(lo) >= 179.9:
        return False
    return True


def _resolve_active_coords(lat_v: Any, lon_v: Any) -> tuple[float, float, bool]:
    if _valid_coords(lat_v, lon_v):
        coords = (float(lat_v), float(lon_v))
        st.session_state["last_valid_coords"] = coords
        return coords[0], coords[1], False
    last = st.session_state.get("last_valid_coords")
    if isinstance(last, (tuple, list)) and len(last) == 2 and _valid_coords(last[0], last[1]):
        return float(last[0]), float(last[1]), True
    fallback_lat = float(DEFAULT_LAT) if _valid_coords(DEFAULT_LAT, DEFAULT_LON) else 28.6689
    fallback_lon = float(DEFAULT_LON) if _valid_coords(DEFAULT_LAT, DEFAULT_LON) else -95.9431
    return fallback_lat, fallback_lon, True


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


def _call_compatible(fn: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
    sig = inspect.signature(fn)
    accepts_var_kw = any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    )
    filtered = kwargs if accepts_var_kw else {
        k: v for k, v in kwargs.items() if k in sig.parameters
    }
    return fn(*args, **filtered)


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
        recs.append(
            {
                **item,
                "lat": lat,
                "lon": lon,
                "name": item.get("name") or spot.get("name") or "Recommended spot",
                "score": item.get("score", 0),
                "structure": item.get("structure") or spot.get("structure") or "",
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
        if tide_events is None:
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
    A database problem returns empty lists plus a message instead of crashing the page."""
    try:
        spots = catchlog.list_spots() or []
        catches = catchlog.list_catches() or []
        valid_spots: list[dict[str, Any]] = []
        for s in spots:
            if not isinstance(s, dict):
                continue
            if not _valid_coords(s.get("lat"), s.get("lon")):
                continue
            valid_spots.append({**s, "lat": float(s["lat"]), "lon": float(s["lon"])})
        valid_catches = [c for c in catches if isinstance(c, dict)]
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


def main() -> None:
    page = st.sidebar.radio(
        "Page",
        ["Conditions & forecast", "Weekly forecast", "Daily report",
         "Catch log & learned spots", "Import spots"],
        key="page",
    )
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

    init_lat, init_lon, _ = _resolve_active_coords(
        st.session_state.get("lat"), st.session_state.get("lon")
    )
    if "lat" not in st.session_state:
        st.session_state["lat"] = init_lat
    if "lon" not in st.session_state:
        st.session_state["lon"] = init_lon

    sb = st.sidebar
    sb.header("Setup")

    mode = sb.radio("Mode", ["Saltwater Mode", "Freshwater Mode"], key="mode")
    fresh = mode == "Freshwater Mode"
    species_names = [
        n for n, p in SPECIES_DB.items() if (p.category == "Freshwater") == fresh
    ]
    selected = sb.multiselect(
        "Target species (pick one or more)", species_names, default=species_names[:1],
        key=f"species_{mode}",
    )
    if not selected:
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
            if results:
                best = results[0]
                st.session_state["lat"] = float(best["latitude"])
                st.session_state["lon"] = float(best["longitude"])
                st.session_state["last_valid_coords"] = (float(best["latitude"]), float(best["longitude"]))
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
            st.session_state["last_valid_coords"] = (float(coords["latitude"]), float(coords["longitude"]))
        else:
            sb.info("Waiting for browser location permission...")
    lat = sb.number_input("Latitude", -90.0, 90.0, key="lat", format="%.4f", step=0.01)
    lon = sb.number_input("Longitude", -180.0, 180.0, key="lon", format="%.4f", step=0.01)
    radius_nm = sb.slider("Search radius (NM)", 0.5, 25.0, 5.0, 0.5, key="radius")
    show_zones = sb.checkbox(
        "Show estimated search zones (experimental)", value=False, key="show_zones",
        help="Auto-generated from weather and tide only. They are NOT spots you saved.",
    )

    active_lat, active_lon, using_fallback_coords = _resolve_active_coords(lat, lon)
    if using_fallback_coords:
        st.session_state["lat"] = active_lat
        st.session_state["lon"] = active_lon
        sb.caption(
            f"Showing last valid area ({active_lat:.4f}, {active_lon:.4f}) instead of "
            f"out-of-range coordinates ({float(lat):.4f}, {float(lon):.4f})."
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

    visible_errors = {
        k: v for k, v in errors.items()
        if not (using_fallback_coords and k.startswith("marine-"))
    }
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
    elif not fresh and val["sst_f"] is not None:
        temp_f, temp_key, temp_note = float(val["sst_f"]), "SST", "Model grid cell"
    elif val["air_temp_f"] is not None:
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
            wk_name = st.selectbox("Species for the feeding scores", selected, key="weekly_species")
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
            cur=cur_now, temp_key=temp_key, temp_f=temp
