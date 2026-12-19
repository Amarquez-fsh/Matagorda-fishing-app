from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import streamlit as st

from fishing import net
from fishing.astro import moon_phase_name, suggest_light_window, suggest_tide_cycle, sun_summary
from fishing.catch_ui import (
    render_action_buttons,
    render_saved_map,
    _rec_tab as todays_best_tab,
    _hist_tab as history_tab,
)
from fishing.constants import (
    DEFAULT_LAT,
    DEFAULT_LON,
    LIGHT_WINDOWS,
    MOON_PHASES,
    TIDE_CYCLES,
)
from fishing.formatting import fmt_or_unavail, fmt_local, viewer_tz
from fishing.noaa import fetch_noaa
from fishing.weather import fetch_conditions, fetch_hourly, compute_trends
from fishing.geo import cardinal
from fishing.zones import SALTWATER_ZONES, check_zone
from fishing.species import SPECIES_DB


st.set_page_config(
    page_title="Reef IQ - Private Fishing",
    page_icon="🎣",
    layout="wide",
    initial_sidebar_state="collapsed",
)


# ------------- CONDITIONS BLOCK (copied & simplified from original app) ------------

def conditions_block(
    *,
    mode: str,
    species_name: str,
    saltwater_zone: str,
    force_salt: bool,
    lat: float,
    lon: float,
    radius_nm: float,
    use_wt: bool,
    wt_val: float | None,
) -> dict[str, Any]:
    """Return a dict with all the info we need to render conditions + map + scoring."""
    fresh = mode == "Freshwater Mode"
    profile = SPECIES_DB[species_name]

    now_utc = datetime.now(timezone.utc)
    moon_phase = moon_phase_name(now_utc)

    # Fetch current conditions
    readings, errors = fetch_conditions(float(lat), float(lon))
    zone = check_zone(float(lat), float(lon), mode, saltwater_zone, force_salt)
    val = {k: r.value for k, r in readings.items()}

    tide_info = None
    if not fresh and zone["ok"]:
        noaa_readings, tide_info, noaa_errors = fetch_noaa(float(lat), float(lon), now_utc)
        readings.update(noaa_readings)
        errors.update(noaa_errors)

    sun = sun_summary(float(lat), float(lon), now_utc)
    tz, tz_name = viewer_tz()

    trends = None
    hourly = None
    try:
        hourly = fetch_hourly(float(lat), float(lon))
        trends = compute_trends(hourly, now_utc)
    except Exception as e:
        errors["weather-trends"] = net.short_err(e)

    if errors:
        st.warning(
            "Some data requests failed or returned nothing. Affected values are shown as "
            "'Unavailable' and left out of scoring (not replaced with defaults): "
            + "; ".join(f"{k}: {v}" for k, v in errors.items())
        )

    # Show top-level current metrics (like original)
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

    # Zone suitability message
    getattr(st, zone["level"] if zone["level"] in ("success", "warning", "info") else "info")(
        zone["msg"]
    )
    if not zone["ok"]:
        # If zone isn't ok, we stop before deeper analysis
        return {
            "fresh": fresh,
            "profile": profile,
            "readings": readings,
            "errors": errors,
            "tide_info": tide_info,
            "sun": sun,
            "tz": tz,
            "tz_name": tz_name,
            "trends": trends,
            "hourly": hourly,
            "zone": zone,
            "val": val,
        }

    # Light panel (like original)
    st.subheader("Light")
    l1, l2, l3, l4 = st.columns(4)
    light_window = sun["window"]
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
        f"Times shown in your browser time zone ({tz_name}). Sun position is computed from "
        f"date, time and location. Moon: {moon_phase}. "
        f"UV index: {'n/a' if uv is None else f'{uv:.0f}'}; visibility: "
        f"{'n/a' if vis is None else f'{vis:g} mi'}; cloud cover: "
        f"{'n/a' if cl is None else f'{cl:.0f}%'} (model values)."
    )

    # Weather trends (like original)
    st.subheader("Weather trends and outlook")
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
            "Rain past 24 h / 72 h",
            f"{fmt_or_unavail(trends['rain_24h'], 'in', '.2f')} / "
            f"{fmt_or_unavail(trends['rain_72h'], 'in', '.2f')}",
        )
        o12 = trends["outlook"][12]
        w4.metric("Rain next 12 h", fmt_or_unavail(o12["rain_in"], "in", ".2f"))

    return {
        "fresh": fresh,
        "profile": profile,
        "readings": readings,
        "errors": errors,
        "tide_info": tide_info,
        "sun": sun,
        "tz": tz,
        "tz_name": tz_name,
        "trends": trends,
        "hourly": hourly,
        "zone": zone,
        "val": val,
    }


# -------------------------------------------------------------------
# MAIN
# -------------------------------------------------------------------

def main() -> None:
    # Display mode toggle (for future theme work; currently only affects config.toml)
    with st.sidebar:
        st.markdown("#### Display mode")
        _day_mode = st.toggle("Daylight mode (bright for sun)", value=False, key="reef_day_mode")

        # Basic setup, same as original
        mode = st.radio("Mode", ["Saltwater Mode", "Freshwater Mode"], key="reef_mode")
        fresh = mode == "Freshwater Mode"
        species_names = [n for n, p in SPECIES_DB.items() if (p.category == "Freshwater") == fresh]
        species_name = st.selectbox("Target species", species_names, key="reef_species")
        profile = SPECIES_DB[species_name]

        saltwater_zone = "Bay / Inshore"
        force_salt = False
        if not fresh:
            saltwater_zone = st.selectbox("Water type", SALTWATER_ZONES, key="reef_zone")
            force_salt = st.checkbox("Treat as saltwater anyway", key="reef_force_salt")

        if "reef_lat" not in st.session_state:
            st.session_state["reef_lat"] = DEFAULT_LAT
        if "reef_lon" not in st.session_state:
            st.session_state["reef_lon"] = DEFAULT_LON

        lat = st.number_input("Latitude", -90.0, 90.0, st.session_state["reef_lat"], 0.01, format="%.4f", key="reef_lat")
        lon = st.number_input("Longitude", -180.0, 180.0, st.session_state["reef_lon"], 0.01, format="%.4f", key="reef_lon")
        radius_nm = st.slider("Search radius (NM)", 0.5, 25.0, 5.0, 0.5, key="reef_radius")

        use_wt = st.checkbox("I know the water temperature", key="reef_use_wt")
        wt_val = st.number_input("Water temp (°F)", 30.0, 100.0, 70.0, 0.5, key="reef_wt_val") if use_wt else None

    # HEADER
    st.title("Reef IQ — Private Fishing Dashboard")
    st.caption("Single-page view of your conditions, spots, and learned recommendations.")

    # ACTION BUTTONS (same as original)
    render_action_buttons()

    # CONDITIONS (exact same values as original, just grouped)
    ctx = conditions_block(
        mode=mode,
        species_name=species_name,
        saltwater_zone=saltwater_zone,
        force_salt=force_salt,
        lat=float(lat),
        lon=float(lon),
        radius_nm=float(radius_nm),
        use_wt=use_wt,
        wt_val=wt_val,
    )

    if not ctx["zone"]["ok"]:
        # Already showed warning; nothing more to do
        return

    st.divider()

    # MAP + TODAY'S BEST + HISTORY (reusing your catch_ui pieces)
    st.subheader("Your spots and catches")
    render_saved_map(float(lat), float(lon), zoom=11, key="reef_saved_map")

    st.subheader("Today's best")
    todays_best_tab()

    st.subheader("Catch history")
    history_tab()


if __name__ == "__main__":
    main()
