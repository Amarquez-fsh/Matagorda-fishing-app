"""Streamlit UI for the fishing intelligence prototype. Run: streamlit run app.py"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any

import streamlit as st
from streamlit_folium import st_folium
from streamlit_js_eval import get_geolocation

from fishing import catchlog, learn, net
from fishing.catch_ui import render_history_section, render_log_section
from fishing.astro import moon_phase_name, suggest_light_window, suggest_tide_cycle, sun_summary
from fishing.constants import DEFAULT_LAT, DEFAULT_LON, LIGHT_WINDOWS, MOON_PHASES, TIDE_CYCLES, WEATHER_PROVIDER
from fishing.forecast import WINDOWS, best_times, hourly_feeding, window_summary
from fishing.formatting import fmt_duration, fmt_hour, fmt_local, fmt_or_unavail, viewer_tz
from fishing.geo import calc_nm, cardinal
from fishing.mapview import AREA_NM, build_map
from fishing.models import Reading
from fishing.noaa import MAX_MEASURED_TEMP_NM, fetch_noaa, fetch_tide_events
from fishing.scoring import TEMP_SOURCE_LABEL, generate_all_candidate_spots, summarize_species
from fishing.species import SPECIES_DB
from fishing.weather import compute_trends, fetch_conditions, fetch_hourly, forecast_hours, trend_notes
from fishing.zones import SALTWATER_ZONES, check_zone

st.set_page_config(
    page_title="Saltwater & Freshwater Fishing Intelligence",
    layout="wide",
    initial_sidebar_state="expanded",
)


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


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2, dl = math.radians(lat1), math.radians(lat2), math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return math.degrees(math.atan2(y, x)) % 360.0


def species_panel(
    name: str,
    summary: dict[str, Any],
    learned: list[dict[str, Any]],
    all_catches: list[dict[str, Any]],
    zone: dict[str, Any],
) -> None:
    """Feeding score, best learned spot and tackle advice for one target species."""
    profile = SPECIES_DB[name]
    st.subheader(profile.common_name)
    st.caption(f"{profile.scientific_name} · {profile.category}")
    if not summary["zone_ok"]:
        st.warning(
            f"{profile.common_name} is mainly a {profile.category.lower()} species, which "
            f"is a poor match for '{zone['zone']}'. Scores are reduced. Change the water "
            "type if that is wrong."
        )

    m1, m2, m3 = st.columns(3)
    hs = summary["habitat_suitability"]
    m1.metric("Habitat fit", "Unknown" if hs is None else f"{hs}%")
    m2.metric("Feeding", f"{summary['feeding_activity']}% ({summary['activity_label']})")
    m3.metric("Confidence", f"{summary['confidence']}%")
    st.caption(
        "Confidence reflects data availability and is capped at 60% until real habitat "
        "data is added."
    )

    n_logged = sum(1 for c in all_catches if c["species"] == name)
    if learned:
        top = learned[0]
        st.markdown(
            f"**Best learned spot:** {top['lat']:.4f}, {top['lon']:.4f} · match "
            f"**{top['score']}** · {top['n_similar']} of {top['n_catches']} catches there "
            f"were in conditions like now (confidence {top['confidence']})."
        )
        if top["top_baits"]:
            st.markdown("**Worked in similar conditions:** "
                        + "; ".join(b for b, _ in top["top_baits"]))
    elif n_logged:
        st.info(f"None of your {n_logged} {profile.common_name} catch(es) are in your area. "
                "Set the location to where you fish (place name or coordinates).")
    else:
        st.info(f"No {profile.common_name} catches logged yet. Spot recommendations start "
                "once you log some; every catch you add makes them better.")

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


SUMMARY_RADIUS_NM = 5.0   # internal: area used by the condition-based tackle/feeding summary
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"


def set_location_from_query(query: str, sb: Any) -> None:
    """Look a place name up with Open-Meteo geocoding and move the search center there."""
    try:
        j = net.get_json(GEOCODE_URL, tuple(sorted({
            "name": query.strip(), "count": "5", "language": "en", "format": "json"}.items())))
        results = j.get("results") or []
        if not results:
            sb.warning("No matching city, port, or area found.")
            return
        best = results[0]
        st.session_state["lat"] = float(best["latitude"])
        st.session_state["lon"] = float(best["longitude"])
        where = best.get("name", "") + (f", {best['admin1']}" if best.get("admin1") else "")
        sb.success(f"Set to {where} ({best['latitude']:.4f}, {best['longitude']:.4f})")
    except Exception as e:
        sb.warning(f"Location lookup failed: {net.short_err(e)}")


def main() -> None:
    net.reset_stale()
    st.title("Saltwater & Freshwater Fishing Intelligence")
    st.caption(
        "Prototype. Weather and ocean model values come from Open-Meteo. Tides, buoy "
        "readings and station water temperatures come from NOAA. Spot locations are "
        "condition-scored search zones, not surveyed fish locations or habitat."
    )

    if "lat" not in st.session_state:
        st.session_state["lat"] = DEFAULT_LAT
    if "lon" not in st.session_state:
        st.session_state["lon"] = DEFAULT_LON

    sb = st.sidebar
    sb.header("Setup")

    mode = sb.radio("Mode", ["Saltwater Mode", "Freshwater Mode"], key="mode")
    fresh = mode == "Freshwater Mode"
    species_names = [
        n for n, p in SPECIES_DB.items() if (p.category == "Freshwater") == fresh
    ]
    selected = sb.multiselect(
        "Target species (pick one or more)", species_names, default=species_names[:1],
        key=f"species_{mode}",  # separate state per mode so switching never keeps invalid picks
    )
    if not selected:
        sb.warning(f"Pick at least one species. Showing {species_names[0]} for now.")
        selected = species_names[:1]

    saltwater_zone = "Bay / Inshore"
    force_salt = False
    if not fresh:
        saltwater_zone = sb.selectbox("Water type", SALTWATER_ZONES, key="zone")
        force_salt = sb.checkbox("Treat as saltwater anyway", key="force_salt")

    sb.subheader("Location")
    if sb.checkbox("Use my GPS location", key="use_gps"):
        loc = get_geolocation()
        coords = (loc or {}).get("coords") if isinstance(loc, dict) else None
        if coords and "latitude" in coords and "longitude" in coords:
            st.session_state["lat"] = float(coords["latitude"])
            st.session_state["lon"] = float(coords["longitude"])
        else:
            sb.info("Waiting for browser location permission...")
    place_query = sb.text_input(
        "City, port, or area", placeholder="e.g. Matagorda, Port Aransas", key="place_query"
    )
    if sb.button("Set location", key="set_location") and place_query.strip():
        set_location_from_query(place_query, sb)
    lat = sb.number_input("Latitude", -90.0, 90.0, key="lat", format="%.4f", step=0.01)
    lon = sb.number_input("Longitude", -180.0, 180.0, key="lon", format="%.4f", step=0.01)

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
        "Moon phase and sun position are computed. Clarity is your input. In Auto mode "
        "tides come from NOAA predictions and the light window from the sun's position; "
        "the manual boxes are used only in Manual mode or if Auto is unavailable."
    )

    # ---- data -------------------------------------------------------------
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
            "Some data requests failed or returned nothing. Affected values are shown as "
            "'Unavailable' and left out of scoring (not replaced with defaults): "
            + "; ".join(f"{k}: {v}" for k, v in errors.items())
        )
    stale = net.stale_notes()
    if stale:
        st.info("A data service did not respond, so the last good copy is shown instead: "
                + "; ".join(stale) + ". Values are labelled with their own timestamps in "
                "'Data quality' below.")
    if errors or stale:
        if st.button("Retry data requests", key="retry_data"):
            st.rerun()

    render_log_section()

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

    # ---- light panel ------------------------------------------------------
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

    # ---- weather trends ---------------------------------------------------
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

    # ---- NOAA panel (saltwater) ------------------------------------------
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

    # ---- effective tide inputs -------------------------------------------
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

    # ---- water temperature choice ----------------------------------------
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
                grid_lat=float(lat), grid_lon=float(lon)),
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
                                  grid_lat=float(lat), grid_lon=float(lon)))
    with st.expander("Data quality: where every value comes from"):
        st.dataframe(data_quality_rows(readings, extras), width="stretch", hide_index=True)
        st.caption(
            "'measured' = reading from a real station/buoy (distance shown). 'modeled' = "
            "output of a weather/ocean model at the grid cell shown, not a sensor at your "
            "spot. 'forecast' = NOAA prediction. 'user-entered', 'computed' and "
            "'estimated' are labeled as such."
        )

    # ---- scoring ----------------------------------------------------------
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
    # Feeding score, tackle and "why" are condition-based, one set per target species.
    summaries: dict[str, dict[str, Any]] = {}
    for name in selected:
        common = dict(profile=SPECIES_DB[name], **base)
        spots = generate_all_candidate_spots(
            center_lat=float(lat), center_lon=float(lon), radius_nm=SUMMARY_RADIUS_NM, **common
        )
        summaries[name] = summarize_species(
            spots=spots,
            temp_source=temp_key,
            clarity_level=clarity_level,
            data_completeness=completeness,
            forecast_window="Now (current conditions)",
            context_notes=trend_notes(trends) if trends else [],
            **common,
        )

    # Spots come only from YOUR logged catches: compare today's conditions with the
    # conditions of every past catch of the selected species.
    all_catches = catchlog.list_catches()
    current_feats = {
        "water_temp_f": temp_f,
        "air_temp_f": val["air_temp_f"],
        "wind_mph": val["wind_speed_mph"],
        "wind_dir_deg": val["wind_dir_deg"],
        "pressure_d3": trends["pressure_d3"] if trends else None,
        "cloud_pct": val["cloud_cover_pct"],
        "tide_state": tide_state,
        "tide_cycle": tide_cycle,
        "light_window": light_window,
    }
    here = (float(lat), float(lon))
    learned = learn.recommend(all_catches, current_feats, species=selected,
                              center=here, max_dist_nm=AREA_NM)
    learned_by = {n: learn.recommend(all_catches, current_feats, species=n,
                                     center=here, max_dist_nm=AREA_NM) for n in selected}
    st.session_state["target_species"] = list(selected)
    target_label = ", ".join(selected)

    # ---- layout -----------------------------------------------------------
    left, right = st.columns([3, 2])

    with left:
        st.subheader("Map")
        fmap = build_map(
            lat=float(lat), lon=float(lon),
            catches=all_catches, learned=learned, tz=tz,
        )
        st_folium(fmap, height=560, use_container_width=True, returned_objects=[])
        if not all_catches:
            st.caption("No catches logged yet. Open 'Log a catch from a photo' above "
                       "and it appears here as a pin.")
        else:
            st.caption(
                f"Pins are your {len(all_catches)} logged catch(es); click one for details. "
                "Circles are learned spots for your target species, sized and colored by how "
                "closely today's conditions match the conditions of your past catches there "
                "(green 60+, orange 30+)."
            )

    with right:
        if len(selected) == 1:
            n = selected[0]
            species_panel(n, summaries[n], learned_by[n], all_catches, zone)
        else:
            for tab, n in zip(st.tabs(selected), selected):
                with tab:
                    species_panel(n, summaries[n], learned_by[n], all_catches, zone)

    if learned:
        st.subheader(f"Learned spots for {target_label}")
        st.dataframe(
            [
                {
                    "Rank": i,
                    "Match": sp["score"],
                    "Species caught": ", ".join(f"{k} ×{v}" for k, v in sp["species"].items()),
                    "Catches": sp["n_catches"],
                    "In similar conditions": sp["n_similar"],
                    "What worked": "; ".join(b for b, _ in sp["top_baits"]),
                    "Direction": cardinal(bearing_deg(float(lat), float(lon), sp["lat"], sp["lon"])),
                    "Distance (NM)": round(calc_nm(float(lat), float(lon), sp["lat"], sp["lon"]), 1),
                    "Lat": round(sp["lat"], 4),
                    "Lon": round(sp["lon"], 4),
                }
                for i, sp in enumerate(learned[:5], start=1)
            ],
            width="stretch",
            hide_index=True,
        )
        st.caption("Built only from catches you logged, so it is only as good as your log: "
                   "spots you fish often look better, and spots you never fished are invisible.")

    render_history_section()

    fargs = dict(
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
    if len(selected) == 1:
        forecast_section(profile=SPECIES_DB[selected[0]], **fargs)
    else:
        st.subheader("Forecast: best fishing times by species")
        for tab, n in zip(st.tabs(selected), selected):
            with tab:
                forecast_section(profile=SPECIES_DB[n], **fargs)


main()
