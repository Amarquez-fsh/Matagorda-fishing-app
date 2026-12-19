from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import streamlit as st

from fishing import net
from fishing.astro import moon_phase_name, sun_summary
from fishing.catch_ui import (
    render_action_buttons,
    render_saved_map,
    _rec_tab as todays_best_tab,
    _hist_tab as history_tab,
)
from fishing.constants import DEFAULT_LAT, DEFAULT_LON
from fishing.formatting import fmt_or_unavail, fmt_local, viewer_tz
from fishing.noaa import fetch_noaa
from fishing.weather import fetch_conditions, fetch_hourly, compute_trends
from fishing.geo import cardinal
from fishing.zones import SALTWATER_ZONES, check_zone
from fishing.species import SPECIES_DB

from reef_ui import apply_global_styles, header, section_title, condition_cards


st.set_page_config(
    page_title="Reef IQ - Private Fishing",
    page_icon="🎣",
    layout="wide",
    initial_sidebar_state="collapsed",
)


@st.cache_data(ttl=900, show_spinner=False)
def _snap_conditions(lat: float, lon: float, now_iso: str) -> dict[str, Any]:
    now_utc = datetime.fromisoformat(now_iso)
    readings, errors = fetch_conditions(float(lat), float(lon))
    return {
        "readings": readings,
        "errors": errors,
        "time": now_utc,
    }


def conditions_block(
    *,
    mode: str,
    species_name: str,
    saltwater_zone: str,
    force_salt: bool,
    lat: float,
    lon: float,
) -> dict[str, Any]:
    """Use your original logic to fetch and display conditions, just styled."""
    fresh = mode == "Freshwater Mode"
    profile = SPECIES_DB[species_name]

    tz, tz_name = viewer_tz()
    now_utc = datetime.now(timezone.utc).replace(microsecond=0)
    snap = _snap_conditions(lat, lon, now_utc.isoformat())
    readings = snap["readings"]
    errors: dict[str, str] = snap["errors"] or {}
    val = {k: r.value for k, r in readings.items()}

    zone = check_zone(float(lat), float(lon), mode, saltwater_zone, force_salt)

    tide_info = None
    if not fresh and zone["ok"]:
        try:
            noaa_readings, tide_info, noaa_errors = fetch_noaa(float(lat), float(lon), now_utc)
            readings.update(noaa_readings)
            errors.update(noaa_errors)
            val.update({k: r.value for k, r in noaa_readings.items()})
        except Exception as e:
            errors["noaa"] = net.short_err(e)

    sun = sun_summary(float(lat), float(lon), now_utc)
    trends = None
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

    # --- styled "Conditions now" cards ---

    section_title("Conditions now")
    st.caption(f"Near {lat:.2f}, {lon:.2f} · times in {tz_name}")

    wind_speed = val.get("wind_speed_mph")
    wind_dir = val.get("wind_dir_deg")
    if wind_speed is None:
        wind_main = "n/a"
        wind_sub = "Wind speed unavailable"
    else:
        if wind_dir is not None:
            wind_main = f"{wind_speed:.0f} mph {cardinal(wind_dir)}"
        else:
            wind_main = f"{wind_speed:.0f} mph"
        wind_sub = "Model wind at surface"

    tide_state = None
    tide_cycle = None
    if tide_info:
        tide_state = tide_info["state"]
        tide_cycle = tide_info["cycle"]
    else:
        tide_state = "N/A" if fresh else "Unavailable"

    if tide_cycle:
        tide_sub = tide_cycle
    elif fresh:
        tide_sub = "No tide (freshwater)"
    else:
        tide_sub = "No NOAA tide here"

    tide_main = tide_state or "n/a"

    water_temp = val.get("sst_f")
    if water_temp is not None:
        wt_main = f"{water_temp:.0f}°F"
        wt_sub = "Sea surface temp (model)"
    else:
        wt_main = "n/a"
        wt_sub = "Water temp unavailable"

    pressure_hpa = val.get("pressure_hpa")
    if pressure_hpa is not None:
        inhg = pressure_hpa * 0.029529983
        pr_main = f"{inhg:.2f} inHg"
        pr_sub = f"{pressure_hpa:.0f} hPa"
    else:
        pr_main = "n/a"
        pr_sub = "Pressure unavailable"

    cloud = val.get("cloud_cover_pct")
    cloud_main = f"{cloud:.0f}%" if cloud is not None else "n/a"
    cloud_sub = "Cloud cover"

    precip = val.get("precip_in")
    precip_main = f"{precip:.2f} in" if precip is not None else "n/a"
    precip_sub = "Recent precipitation"

    cards = [
        {"label": "Wind", "value": wind_main, "sub": wind_sub, "style": "soft"},
        {"label": "Tide", "value": tide_main, "sub": tide_sub, "style": "accent"},
        {"label": "Water Temp", "value": wt_main, "sub": wt_sub},
        {"label": "Pressure", "value": pr_main, "sub": pr_sub},
        {"label": "Cloud Cover", "value": cloud_main, "sub": cloud_sub},
        {"label": "Rain", "value": precip_main, "sub": precip_sub},
    ]
    condition_cards(cards)

    # --- extra metrics, same as original, just below cards ---

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Air temp", fmt_or_unavail(val.get("air_temp_f"), "°F", ".0f"))

    wind_txt = (
        "Unavailable"
        if val.get("wind_speed_mph") is None
        else f"{val['wind_speed_mph']:.0f} mph"
        + (f" {cardinal(val['wind_dir_deg'])}" if val.get("wind_dir_deg") is not None else "")
    )
    c2.metric("Wind (raw)", wind_txt)
    c3.metric("Gusts", fmt_or_unavail(val.get("wind_gusts_mph"), "mph", ".0f"))
    c4.metric("Wave height (model)", fmt_or_unavail(val.get("wave_height_m"), "m"))

    getattr(st, zone["level"] if zone["level"] in ("success", "warning", "info") else "info")(
        zone["msg"]
    )
    if not zone["ok"]:
        return {
            "fresh": fresh,
            "profile": profile,
            "zone": zone,
            "sun": sun,
            "trends": trends,
            "tide_info": tide_info,
            "val": val,
        }

    # --- light panel, as original ---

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
    moon_phase = moon_phase_name(now_utc)
    uv = trends["uv_index"] if trends else None
    vis = trends["visibility_mi"] if trends else None
    cl = val.get("cloud_cover_pct")
    st.caption(
        f"Times shown in your browser time zone ({tz_name}). Sun position is computed. "
        f"Moon: {moon_phase}. UV index: {'n/a' if uv is None else f'{uv:.0f}'}; visibility: "
        f"{'n/a' if vis is None else f'{vis:g} mi'}; cloud cover: "
        f"{'n/a' if cl is None else f'{cl:.0f}%'} (model values)."
    )

    # --- weather trends as original ---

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
        "zone": zone,
        "sun": sun,
        "trends": trends,
        "tide_info": tide_info,
        "val": val,
    }


def main() -> None:
    # Display mode toggle (night vs bright daylight)
    with st.sidebar:
        st.markdown("#### Display mode")
        day_mode = st.toggle("Daylight mode (bright for sun)", value=False, key="reef_day_mode")

        # Core controls, mirroring original app
        mode = st.radio("Mode", ["Saltwater Mode", "Freshwater Mode"], key="reef_mode")
        fresh = mode == "Freshwater Mode"
        species_names = [n for n, p in SPECIES_DB.items() if (p.category == "Freshwater") == fresh]
        species_name = st.selectbox("Target species", species_names, key="reef_species")

        saltwater_zone = "Bay / Inshore"
        force_salt = False
        if not fresh:
            saltwater_zone = st.selectbox("Water type", SALTWATER_ZONES, key="reef_zone")
            force_salt = st.checkbox("Treat as saltwater anyway", key="reef_force_salt")

        if "reef_lat" not in st.session_state:
            st.session_state["reef_lat"] = DEFAULT_LAT
        if "reef_lon" not in st.session_state:
            st.session_state["reef_lon"] = DEFAULT_LON

        lat = st.number_input(
            "Latitude", -90.0, 90.0, st.session_state["reef_lat"], 0.01, format="%.4f", key="reef_lat"
        )
        lon = st.number_input(
            "Longitude", -180.0, 180.0, st.session_state["reef_lon"], 0.01, format="%.4f", key="reef_lon"
        )
        radius_nm = st.slider("Search radius (NM)", 0.5, 25.0, 5.0, 0.5, key="reef_radius")

    apply_global_styles(day_mode=day_mode)

    # HEADER
    header(float(lat), float(lon), day_mode)

    # Action buttons (photo upload, add structure) – exactly like original
    render_action_buttons()

    # CONDITIONS
    ctx = conditions_block(
        mode=mode,
        species_name=species_name,
        saltwater_zone=saltwater_zone,
        force_salt=force_salt,
        lat=float(lat),
        lon=float(lon),
    )

    if not ctx["zone"]["ok"]:
        # Zone mismatch (e.g., freshwater species in saltwater zone) – same behavior as original.
        return

    st.divider()

    # MAP + TODAY'S BEST + HISTORY
    section_title("Your spots and catches")
    render_saved_map(float(lat), float(lon), zoom=11, key="reef_saved_map")

    section_title("Today’s best")
    todays_best_tab()

    section_title("Catch history")
    history_tab()


if __name__ == "__main__":
    main()
