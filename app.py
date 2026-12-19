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

from fishing import net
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

# ---------- PAGE CONFIG ----------

st.set_page_config(
    page_title="Saltwater & Freshwater Fishing Intelligence",
    layout="wide",
    initial_sidebar_state="expanded",
)

PAGES = ["Conditions & forecast", "Weekly forecast", "Import spots", "Catch log & learned spots"]

# Sidebar widget keys on the conditions page
_CONDITIONS_KEYS = (
    "lat", "lon", "mode", "species", "zone", "force_salt", "place_query", "use_gps", "radius",
    "use_wt", "wt_val", "moon", "tide_input", "tide_state", "tide_cycle", "light_input",
    "light", "clarity", "show_zones",
)


# ---------- HELPERS ----------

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


# ---------- FORECAST SECTION (kept, just visually grouped) ----------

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
    st.markdown("### Forecast: next best fishing times")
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
            st.markdown("**Best times in this window**")
            if best["flat"]:
                st.markdown("- Every hour scores about the same.")
            elif not best["ranges"]:
                st.markdown("- No hour is recommended in this window.")
            for r in best["ranges"]:
                when = fmt_hour(r["start"], tz, now_utc)
                if r["hours"] > 1:
                    when += f" to {fmt_hour(r['end'], tz, now_utc)}"
                why = ", ".join(r["drivers"]) or "no single factor stands out"
                st.markdown(f"- **{when}**: {r['peak']}% ({r['label']}); {why}")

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
        "Each hour is scored by the same feeding heuristic as the main Feeding figure, using "
        "the Open-Meteo hourly forecast (wind, cloud, rain)." + tide_src +
        " Times are in your browser time zone "
        f"({tz_name}). This rates conditions, not guaranteed catch odds."
    )


# ---------- MAIN APP ----------

def main() -> None:
    # --- sidebar: page switch ---
    page = st.sidebar.radio("Page", PAGES, key="page")

    # Pages that don't use the conditions sidebar: keep its widget state alive
    if page in ("Import spots", "Catch log & learned spots"):
        for k in _CONDITIONS_KEYS:
            if k in st.session_state:
                st.session_state[k] = st.session_state[k]
        if page == "Import spots":
            render_import_page()
        else:
            render_catch_page()
        return

    weekly = page == "Weekly forecast"

    # ---------- HEADER ----------
    st.markdown(
        "<h2 style='margin-bottom:0.2rem;'>Saltwater & Freshwater Fishing Intelligence</h2>",
        unsafe_allow_html=True,
    )
    st.caption(
        "Prototype using Open-Meteo for weather/ocean models and NOAA for tides and stations. "
        "Zones are condition-scored areas, not surveyed spots."
    )
    render_action_buttons()

    # ---------- DEFAULT LOCATION ----------
    if "lat" not in st.session_state:
        st.session_state["lat"] = DEFAULT_LAT
    if "lon" not in st.session_state:
        st.session_state["lon"] = DEFAULT_LON

    # ---------- SIDEBAR: QUICK SETUP ----------
    sb = st.sidebar
    sb.header("Setup")

    mode = sb.radio("Mode", ["Saltwater Mode", "Freshwater Mode"], key="mode")
    fresh = mode == "Freshwater Mode"

    species_names = [
        n for n, p in SPECIES_DB.items() if (p.category == "Freshwater") == fresh
    ]
    species_name = sb.selectbox("Target species", species_names, key="species")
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
        if coords and "latitude" in coords and "longitude" in coords:
            st.session_state["lat"] = float(coords["latitude"])
            st.session_state["lon"] = float(coords["longitude"])
        else:
            sb.info("Waiting for browser location permission...")

    lat = sb.number_input("Latitude", -90.0, 90.0, key="lat", format="%.4f", step=0.01)
    lon = sb.number_input("Longitude", -180.0, 180.0, key="lon", format="%.4f", step=0.01)
    radius_nm = sb.slider("Search radius (NM)", 0.5, 25.0, 5.0, 0.5, key="radius")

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
        index=LIGHT_WINDOWS.index(suggest_light_window(lon)),
        key="light",
    )
    clarity_level = sb.selectbox("Water clarity", ["Clear", "Stained / Choppy"], key="clarity")

    sb.caption(
        "Moon phase and sun are computed. In Auto mode, tides use NOAA predictions and light "
        "uses sun position; manual values are fallback or overrides."
    )

    # ---------- DATA FETCH ----------
    readings, errors = fetch_conditions(float(lat), float(lon))
    zone = check_zone(float(lat), float(lon), mode, saltwater_zone, force_salt)

    tide_info: dict[str, Any] | None = None
    if not fresh and zone["ok"]:
        noaa_readings, tide_info, noaa_errors = fetch_noaa(float(lat), float(lon), now_utc)
        readings.update(noaa_readings)
        errors.update(noaa_errors)

    val = {k: r.value for k, r in readings.items()}
    sun = sun_summary(float(lat), float(lon), now_utc)
    tz, tz_name = viewer_tz()

    trends: dict[str, Any] | None = None
    hourly: dict[str, Any] | None = None
    try:
        hourly = fetch_hourly(float(lat), float(lon))
        trends = compute_trends(hourly, now_utc)
    except Exception as e:
        errors["weather-trends"] = net.short_err(e)

    if light_input.startswith("Auto"):
        light_window, light_kind = sun["window"], "computed"
    else:
        light_window, light_kind = light_manual, "user-entered"

    if errors:
        st.warning(
            "Some data requests failed. Affected values show as 'Unavailable' and are left "
            "out of scoring: " + "; ".join(f"{k}: {v}" for k, v in errors.items())
        )

    # ---------- WEEKLY FORECAST PAGE ----------
    if weekly:
        getattr(st, zone["level"] if zone["level"] in ("success", "warning", "info") else "info")(
            zone["msg"]
        )
        if not zone["ok"]:
            st.stop()
        render_weekly_page(
            profile=profile,
            hourly=hourly,
            lat=float(lat),
            lon=float(lon),
            moon_phase=moon_phase,
            fresh=fresh,
            tide_info=tide_info,
            now_utc=now_utc,
            tz=tz,
            tz_name=tz_name,
        )
        return

    # ---------- TOP SUMMARY STRIP (AT A GLANCE) ----------
    # Quick strip: conditions + species score
    top1, top2, top3 = st.columns([2.3, 2.3, 2.0])

    with top1:
        st.markdown("#### Conditions now")
        c1, c2 = st.columns(2)
        c1.metric("Air temp", fmt_or_unavail(val["air_temp_f"], "°F", ".0f"))
        wind_txt = (
            "Unavailable"
            if val["wind_speed_mph"] is None
            else f"{val['wind_speed_mph']:.0f} mph"
            + (f" {cardinal(val['wind_dir_deg'])}" if val["wind_dir_deg"] is not None else "")
        )
        c2.metric("Wind", wind_txt)

        c3, c4 = st.columns(2)
        c3.metric("Gusts", fmt_or_unavail(val["wind_gusts_mph"], "mph", ".0f"))
        c4.metric("Pressure", fmt_or_unavail(val["pressure_hpa"], "hPa", ".0f"))

    with top2:
        st.markdown("#### Tides & water")
        if not fresh and tide_info:
            ti1, ti2 = st.columns(2)
            ti1.metric("Tide stage", tide_info["state"])
            ti2.metric(
                f"Next {tide_info['next_type'].lower()}",
                f"in {fmt_duration(tide_info['mins_to_next'])}",
                f"~{fmt_local(tide_info['next_time'], tz)}",
                delta_color="off",
            )
        else:
            st.metric("Tide stage", "N/A" if fresh else "Unavailable")

        w1, w2 = st.columns(2)
        w1.metric("Sea surface (model)", fmt_or_unavail(val["sst_f"], "°F", ".0f"))
        w2.metric("Wave height (model)", fmt_or_unavail(val["wave_height_m"], "m"))

    # We fill top3 later after scoring (needs summary), for now show placeholder.
    with top3:
        st.markdown("#### Target species")
        st.caption(f"{profile.common_name}")
        st.caption(f"{profile.category}")

    # ---------- LIGHT & SUN PANEL ----------
    st.markdown("### Light & sun")
    l1, l2, l3, l4 = st.columns(4)
    l1.metric("Light window", light_window)
    l2.metric("Sun angle", f"{sun['elevation_deg']:.0f}°")
    ns, nd = sun["next_sunrise"], sun["next_civil_dawn"]
    nss, ndu = sun["next_sunset"], sun["next_civil_dusk"]
    l3.metric(
        "Next sunrise",
        fmt_local(ns, tz),
        None if ns is None else f"first light {fmt_local(nd, tz)}",
        delta_color="off",
    )
    l4.metric(
        "Next sunset",
        fmt_local(nss, tz),
        None if nss is None else f"last light {fmt_local(ndu, tz)}",
        delta_color="off",
    )
    uv = trends["uv_index"] if trends else None
    vis = trends["visibility_mi"] if trends else None
    cl = val["cloud_cover_pct"]
    st.caption(
        f"Times shown in your browser time zone ({tz_name}). Moon: {moon_phase}. "
        f"UV index: {'n/a' if uv is None else f'{uv:.0f}'}; visibility: "
        f"{'n/a' if vis is None else f'{vis:g} mi'}; cloud cover: "
        f"{'n/a' if cl is None else f'{cl:.0f}%'} (model values)."
    )

    # Zone suitability
    getattr(st, zone["level"] if zone["level"] in ("success", "warning", "info") else "info")(
        zone["msg"]
    )
    if not zone["ok"]:
        st.stop()

    # ---------- WEATHER TRENDS (CAN BE SCROLLED IF NEEDED) ----------
    st.markdown("### Weather trends (last/next hours)")
    if trends is None:
        st.info("Hourly trend data unavailable right now; trend analysis was skipped.")
    else:
        w1, w2, w3, w4 = st.columns(4)
        d3 = trends["pressure_d3"]
        w1.metric(
            "Pressure trend",
            trends["pressure_label"],
            None if d3 is None else f"{d3:+.1f} hPa / 3 h",
            delta_color="off",
        )
        w2.metric(
            "Wind steadiness (6 h)",
            trends["wind_steadiness"],
            None if trends["wind_shift_past6"] is None
            else f"{trends['wind_shift_past6']}° shift",
            delta_color="off",
        )
        w3.metric(
            "Rain 24 h / 72 h",
            f"{fmt_or_unavail(trends['rain_24h'], 'in', '.2f')} / "
            f"{fmt_or_unavail(trends['rain_72h'], 'in', '.2f')}",
        )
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
            "Past = model analysis, future = model forecast (Open-Meteo), "
            f"valid {trends['valid_time']:%Y-%m-%d %H:%M} UTC."
        )

    # ---------- NOAA EXTRA PANEL (SALTWATER ONLY, BELOW MAIN SUMMARY) ----------
    if not fresh:
        st.markdown("### NOAA station data")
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
            t4.metric("Cycle vs 2 weeks", tide_info["cycle"].replace(" Tide", ""))
            st.caption(
                f"Predictions for {tide_info['station_name']} (#{tide_info['station_id']}), "
                f"{tide_info['distance_nm']:.0f} NM away."
            )
        else:
            t1.metric("Tide stage", "Unavailable")
            st.caption("No NOAA tide prediction available for this location right now.")

        mr1, mr2, mr3 = st.columns(3)
        for col, key, unit, fmt in (
            (mr1, "coops_wtmp_f", "°F", ".0f"),
            (mr2, "buoy_wtmp_f", "°F", ".0f"),
            (mr3, "buoy_wvht_m", "m", ".1f"),
        ):
            r = readings.get(key)
            label = {
                "coops_wtmp_f": "Water temp (tide station)",
                "buoy_wtmp_f": "Water temp (buoy)",
                "buoy_wvht_m": "Wave height (buoy)",
            }[key]
            col.metric(label, fmt_or_unavail(r.value if r else None, unit, fmt))
            if r and r.value is not None:
                col.caption(r.note)

    # ---------- EFFECTIVE TIDE + TEMP SELECTION ----------
    tide_source_note = ""
    if fresh:
        tide_state, tide_cycle = "N/A", "N/A"
    elif tide_input.startswith("Auto") and tide_info:
        tide_state, tide_cycle = tide_info["state"], tide_info["cycle"]
        tide_source_note = "NOAA prediction"
    else:
        tide_state, tide_cycle = tide_state_manual, tide_cycle_manual
        tide_source_note = "your manual selection"
        if tide_input.startswith("Auto"):
            st.warning("NOAA tide data unavailable: using your manual tide selections.")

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

    kind_for = {
        "USER": "user-entered",
        "MEAS": "measured",
        "SST": "modeled",
        "AIR": "estimated",
        "NONE": "unavailable",
    }

    extras = [
        Reading(
            "Moon phase",
            None,
            moon_phase,
            "computed",
            "Mean synodic-month formula",
            note="Astronomical approximation",
        ),
        Reading(
            "Light window",
            None,
            light_window,
            light_kind,
            "Solar-position calculation" if light_kind == "computed" else "You",
            note=(
                "From sun elevation and time vs. solar noon"
                if light_kind == "computed"
                else "Your manual selection"
            ),
        ),
        Reading(
            "Sun elevation",
            sun["elevation_deg"],
            "°",
            "computed",
            "NOAA solar-calculator equations",
            timestamp=f"{now_utc:%Y-%m-%d %H:%M} UTC",
            grid_lat=float(lat),
            grid_lon=float(lon),
        ),
        Reading(
            "Water clarity",
            None,
            clarity_level,
            "user-entered",
            "You",
        ),
        Reading(
            "Water temperature used in scoring",
            temp_f,
            "°F",
            kind_for[temp_key],
            "You" if temp_key == "USER" else "see note",
            note=f"{TEMP_SOURCE_LABEL[temp_key]}. {temp_note}",
        ),
    ]

    if not fresh:
        if tide_source_note == "NOAA prediction" and tide_info:
            prov = (
                f"NOAA CO-OPS predictions, {tide_info['station_name']} "
                f"(#{tide_info['station_id']})"
            )
            extras += [
                Reading(
                    "Tide stage",
                    None,
                    tide_state,
                    "forecast",
                    prov,
                    distance_nm=tide_info["distance_nm"],
                    note="Derived from predicted high/low times",
                ),
                Reading(
                    "Tide cycle",
                    None,
                    tide_cycle,
                    "forecast",
                    prov,
                    distance_nm=tide_info["distance_nm"],
                    note=(
                        f"Range {tide_info['range_ft']} ft vs "
                        f"{tide_info['mean_range_ft']} ft mean "
                        f"(ratio {tide_info['ratio']})"
                    ),
                ),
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
            extras.append(
                Reading(
                    label,
                    value,
                    unit,
                    kind if value is not None else "unavailable",
                    WEATHER_PROVIDER,
                    timestamp=t_ts,
                    grid_lat=float(lat),
                    grid_lon=float(lon),
                )
            )

    # Data quality moved into an expander near bottom
    # ---------- SCORING ----------
    key_vars = [
        "wind_speed_mph",
        "wind_dir_deg",
        "wind_gusts_mph",
        "cloud_cover_pct",
        "precip_in",
        "pressure_hpa",
    ]
    if not fresh:
        key_vars += ["wave_height_m", "ocean_current_kts", "sst_f"]
    completeness = sum(val.get(k) is not None for k in key_vars) / len(key_vars)

    common = dict(
        profile=profile,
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

    spots = generate_all_candidate_spots(
        center_lat=float(lat),
        center_lon=float(lon),
        radius_nm=float(radius_nm),
        **common,
    )
    heat_points = _organic_heat_points(
        spots=spots,
        center_lat=float(lat),
        center_lon=float(lon),
        radius_nm=float(radius_nm),
    )
    summary = summarize_species(
        spots=spots,
        temp_source=temp_key,
        clarity_level=clarity_level,
        data_completeness=completeness,
        forecast_window="Now (current conditions)",
        context_notes=trend_notes(trends) if trends else [],
        **common,
    )

    if not summary["zone_ok"]:
        st.warning(
            f"{profile.common_name} is mainly a {profile.category.lower()} species, which "
            f"is a poor match for '{zone['zone']}'. Scores are reduced. Change water type "
            "if that is wrong."
        )

    # Fill top-right box now with summary metrics
    with top3:
        st.markdown("#### Target species")
        st.caption(f"{profile.common_name} · {profile.scientific_name}")
        m1, m2 = st.columns(2)
        hs = summary["habitat_suitability"]
        m1.metric("Habitat", "Unknown" if hs is None else f"{hs}%")
        m2.metric("Feeding", f"{summary['feeding_activity']}% ({summary['activity_label']})")
        st.metric("Confidence", f"{summary['confidence']}%")

    # ---------- MAIN LAYOUT: MAP & FISHING INSIGHT ----------
    st.markdown("### Spots, zones, and recommendations")
    left, right = st.columns([3, 2])

    with left:
        if show_zones:
            st.markdown(f"**Estimated search zones for {profile.common_name}**")
            fmap = build_map(
                lat=float(lat),
                lon=float(lon),
                radius_nm=float(radius_nm),
                heat_points=heat_points,
                top_spots=summary["ranked"],
            )
            st_folium(fmap, height=520, use_container_width=True, returned_objects=[])
            st.caption(
                "Heat map = condition scores (wind, tide, light, temperature) around the search "
                "center. It does NOT show surveyed structure, depth, or fish. Orange markers "
                "are the top 5 zones."
            )
        else:
            st.markdown("**Your saved spots & catches**")
            render_saved_map(float(lat), float(lon), zoom=11, key="cond_saved_map")

    with right:
        st.markdown(f"#### {profile.common_name} details")
        st.caption(f"{profile.scientific_name} · {profile.category}")

        if show_zones:
            top = summary["top"]
            st.markdown(
                f"**Top zone now:** {top['cardinal']} of center, {top['dist_nm']} NM "
                f"({top['lat']:.4f}, {top['lon']:.4f}). Look for "
                f"{top['structure'].lower()}, depth ~{top['depth_ft']} ft "
                "(estimated species depth range)."
            )

        st.markdown(
            "**Recommended tackle**"
            + (" (stained / windy)" if summary["is_stained"] else " (clear)")
        )
        t = summary["tackle"]
        st.markdown(
            f"- **Lure/bait:** {t['bait_lure']}\n"
            f"- **Color:** {t['color']}\n"
            f"- **Size/weight:** {t['size_weight']}\n"
            f"- **Presentation:** {t['presentation']}"
        )

        st.markdown("**Why this lines up today**")
        for line in summary["why"]:
            st.markdown(f"- {line}")

        if summary["notes"]:
            st.markdown("**Context (not part of score)**")
            for line in summary["notes"]:
                st.markdown(f"- {line}")

        st.markdown(f"**Typical forage:** {', '.join(summary['forage'])}")
        st.caption("Forage = species knowledge, not a bait observation.")
        st.markdown(f"**Favored structure:** {', '.join(summary['structures'])}")

    if show_zones:
        st.markdown("### Top 5 search zones (table)")
        st.dataframe(
            [
                {
                    "Rank": i,
                    "Score": sp["score"],
                    "Structure to look for": sp["structure"],
                    "Direction": sp["cardinal"],
                    "Distance (NM)": sp["dist_nm"],
                    "Typical depth (ft)": sp["depth_ft"],
                    "Lat": sp["lat"],
                    "Lon": sp["lon"],
                }
                for i, sp in enumerate(summary["ranked"], start=1)
            ],
            width="stretch",
            hide_index=True,
        )

    # ---------- FORECAST SECTION ----------
    forecast_section(
        profile=profile,
        hourly=hourly,
        lat=float(lat),
        lon=float(lon),
        moon_phase=moon_phase,
        fresh=fresh,
        tide_info=tide_info,
        tide_manual=not fresh and tide_input.startswith("Manual"),
        light_manual=not light_input.startswith("Auto"),
        now_utc=now_utc,
        tz=tz,
        tz_name=tz_name,
    )

    # ---------- DATA QUALITY (BOTTOM EXPANDER) ----------
    with st.expander("Data quality: where each value comes from"):
        st.dataframe(data_quality_rows(readings, extras), width="stretch", hide_index=True)
        st.caption(
            "'Measured' = real station/buoy (distance shown). 'Modeled' = model grid value, "
            "not a sensor at your spot. 'Forecast' = NOAA prediction. 'User-entered', "
            "'computed' and 'estimated' are labeled as such."
        )


main()
