"""7-day forecast page: daily overview plus an hour-by-hour breakdown for each day."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import streamlit as st

from fishing import net
from fishing.forecast import best_times, hourly_feeding, window_summary
from fishing.formatting import fmt_hour, fmt_or_unavail
from fishing.geo import cardinal
from fishing.noaa import fetch_tide_events
from fishing.weather import forecast_hours

WEEK_HOURS = 24 * 7

WMO = {
    0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Fog", 51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle",
    56: "Freezing drizzle", 57: "Freezing drizzle", 61: "Light rain", 63: "Rain",
    65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain", 71: "Light snow",
    73: "Snow", 75: "Heavy snow", 77: "Snow grains", 80: "Light showers",
    81: "Showers", 82: "Heavy showers", 85: "Snow showers", 86: "Snow showers",
    95: "Thunderstorms", 96: "Thunderstorms, hail", 99: "Thunderstorms, hail",
}


# ---------- DATA ----------

@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_daily(lat: float, lon: float) -> dict[str, Any]:
    resp = requests.get(
        "https://api.open-meteo.com/v1/forecast",
        params={
            "latitude": lat,
            "longitude": lon,
            "daily": ",".join(
                [
                    "weather_code", "temperature_2m_max", "temperature_2m_min",
                    "precipitation_sum", "precipitation_probability_max",
                    "wind_speed_10m_max", "wind_gusts_10m_max",
                    "wind_direction_10m_dominant", "sunrise", "sunset", "uv_index_max",
                ]
            ),
            "temperature_unit": "fahrenheit",
            "wind_speed_unit": "mph",
            "precipitation_unit": "inch",
            "timezone": "auto",
            "forecast_days": 7,
        },
        timeout=15,
    )
    resp.raise_for_status()
    j = resp.json()
    return {"tz": j.get("timezone") or "UTC", "daily": j["daily"]}


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_waves(lat: float, lon: float) -> dict[str, float | None]:
    """Daily max wave height (m) from the marine model. Empty for inland points."""
    try:
        resp = requests.get(
            "https://marine-api.open-meteo.com/v1/marine",
            params={
                "latitude": lat,
                "longitude": lon,
                "daily": "wave_height_max",
                "timezone": "auto",
                "forecast_days": 7,
            },
            timeout=15,
        )
        resp.raise_for_status()
        d = resp.json()["daily"]
        return dict(zip(d["time"], d["wave_height_max"]))
    except Exception:
        return {}


# ---------- HELPERS ----------

def _at(d: dict[str, list], key: str, i: int) -> Any:
    vals = d.get(key)
    return vals[i] if vals and i < len(vals) else None


def _clock(iso: str | None) -> str:
    if not iso:
        return "n/a"
    try:
        return datetime.fromisoformat(iso).strftime("%I:%M %p").lstrip("0")
    except ValueError:
        return "n/a"


def _local_date(t: Any, loc_tz: ZoneInfo) -> str:
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.astimezone(loc_tz).date().isoformat()


def _wind_text(speed: float | None, deg: float | None) -> str:
    if speed is None:
        return "n/a"
    return f"{speed:.0f} {cardinal(deg)}" if deg is not None else f"{speed:.0f}"


def _best_window_text(best: dict[str, Any], tz: Any, now_utc: datetime) -> str:
    if best["flat"]:
        return "Even all day"
    if not best["ranges"]:
        return "None recommended"
    r = max(best["ranges"], key=lambda x: x["peak"])
    when = fmt_hour(r["start"], tz, now_utc)
    if r["hours"] > 1:
        when += f" to {fmt_hour(r['end'], tz, now_utc)}"
    return when


def _hour_table(win: list[dict[str, Any]], fresh: bool, tz: Any, now_utc: datetime):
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
                "Wind (mph)": _wind_text(r["wind_mph"], r["wind_dir_deg"]),
                "Gusts (mph)": None if r["gust_mph"] is None else round(r["gust_mph"]),
                "Cloud (%)": None if r["cloud_pct"] is None else round(r["cloud_pct"]),
                "Rain (in)": r["precip_in"],
                "Pressure (hPa)": None if r["pressure_hpa"] is None
                else round(r["pressure_hpa"], 1),
                "Thunder": "n/a" if r["thunder"] is None else ("Yes" if r["thunder"] else ""),
            }
        )
        table.append(row)
    return table


# ---------- PAGE ----------

def render_weekly_page(
    *,
    profile: Any,
    hourly: dict[str, Any] | None,
    lat: float,
    lon: float,
    moon_phase: str,
    fresh: bool,
    tide_info: dict[str, Any] | None,
    now_utc: datetime,
    tz: Any,
    tz_name: str,
) -> None:
    st.markdown("### Weekly forecast")
    st.caption(
        f"Next 7 days for {lat:.4f}, {lon:.4f} · target: {profile.common_name}. "
        "Days and times are in the fishing location's time zone."
    )

    # daily model data
    try:
        daily_pkg = _fetch_daily(round(lat, 3), round(lon, 3))
    except Exception as e:
        st.warning(f"Daily forecast unavailable: {net.short_err(e)}")
        return
    d = daily_pkg["daily"]
    try:
        loc_tz = ZoneInfo(daily_pkg["tz"])
    except Exception:
        loc_tz = ZoneInfo("UTC")
    waves = {} if fresh else _fetch_waves(round(lat, 3), round(lon, 3))

    # hourly feeding scores
    by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    tide_events = None
    if hourly is None:
        st.info("Hourly data unavailable, so feeding scores are skipped. Daily weather is shown.")
    else:
        try:
            hours = forecast_hours(hourly, now_utc, WEEK_HOURS)
        except Exception as e:
            hours = []
            st.info(f"Hourly forecast unavailable: {net.short_err(e)}")
        if hours:
            if len(hours) < WEEK_HOURS - 24:
                st.info(
                    f"The hourly source only covers {len(hours)} hours, so later days have "
                    "weather but no feeding scores. If you want all 7 days scored, raise the "
                    "forecast days requested in fishing/weather.py (fetch_hourly) to 8."
                )
            if not fresh and tide_info:
                try:
                    tide_events = fetch_tide_events(tide_info["station_id"], now_utc)
                except Exception as e:
                    st.info(f"NOAA tide predictions could not be loaded ({net.short_err(e)}).")
            elif not fresh:
                st.info("No NOAA tide predictions here, so tide is left out of the scores.")
            rows = hourly_feeding(
                profile, hours, lat=lat, lon=lon, moon_phase=moon_phase,
                tide_events=tide_events,
            )
            for r in rows:
                by_day[_local_date(r["time"], loc_tz)].append(r)

    # ---- overview table ----
    overview, details = [], []
    for i, date_str in enumerate(d["time"]):
        day = datetime.fromisoformat(date_str)
        label = day.strftime("%a %b %d")
        win = by_day.get(date_str, [])
        summ = window_summary(win) if win else None
        best = best_times(win) if win else None
        code = _at(d, "weather_code", i)
        wave = waves.get(date_str)
        overview.append(
            {
                "Day": label,
                "Sky": WMO.get(int(code), "n/a") if code is not None else "n/a",
                "High / Low (°F)": f"{_at(d, 'temperature_2m_max', i):.0f} / "
                                   f"{_at(d, 'temperature_2m_min', i):.0f}"
                if _at(d, "temperature_2m_max", i) is not None else "n/a",
                "Rain (in)": _at(d, "precipitation_sum", i),
                "Rain chance (%)": _at(d, "precipitation_probability_max", i),
                "Wind (mph)": _wind_text(
                    _at(d, "wind_speed_10m_max", i), _at(d, "wind_direction_10m_dominant", i)
                ),
                "Gusts (mph)": None if _at(d, "wind_gusts_10m_max", i) is None
                else round(_at(d, "wind_gusts_10m_max", i)),
                **({} if fresh else {"Waves (m)": None if wave is None else round(wave, 1)}),
                "Avg feeding": f"{summ['avg_feeding']}% ({summ['avg_label']})" if summ else "n/a",
                "Best window": _best_window_text(best, tz=loc_tz, now_utc=now_utc) if best else "n/a",
                "Sunrise": _clock(_at(d, "sunrise", i)),
                "Sunset": _clock(_at(d, "sunset", i)),
            }
        )
        details.append((date_str, label, win, summ, best, i))

    st.markdown("#### Week at a glance")
    st.dataframe(overview, width="stretch", hide_index=True)

    # ---- feeding chart ----
    all_rows = [r for _, _, w, _, _, _ in details for r in w]
    if all_rows:
        chart = pd.DataFrame(
            {
                "Feeding (%)": [r["feeding"] for r in all_rows],
            },
            index=[
                (r["time"] if r["time"].tzinfo else r["time"].replace(tzinfo=timezone.utc))
                .astimezone(loc_tz).replace(tzinfo=None)
                for r in all_rows
            ],
        )
        st.markdown("#### Feeding score across the week")
        st.line_chart(chart, height=220)

    # ---- per-day tabs ----
    st.markdown("#### Day by day")
    tabs = st.tabs([lbl for _, lbl, _, _, _, _ in details])
    for tab, (date_str, label, win, summ, best, i) in zip(tabs, details):
        with tab:
            c1, c2, c3, c4 = st.columns(4)
            hi, lo = _at(d, "temperature_2m_max", i), _at(d, "temperature_2m_min", i)
            c1.metric("High / low", "n/a" if hi is None else f"{hi:.0f}° / {lo:.0f}°F")
            c2.metric(
                "Wind / gusts",
                f"{_wind_text(_at(d, 'wind_speed_10m_max', i), _at(d, 'wind_direction_10m_dominant', i))}"
                f" / {fmt_or_unavail(_at(d, 'wind_gusts_10m_max', i), 'mph', '.0f')}",
            )
            c3.metric(
                "Rain",
                f"{fmt_or_unavail(_at(d, 'precipitation_sum', i), 'in', '.2f')}"
                f" ({_at(d, 'precipitation_probability_max', i) or 0:.0f}%)",
            )
            uv = _at(d, "uv_index_max", i)
            c4.metric("UV max", "n/a" if uv is None else f"{uv:.0f}")

            if not win:
                st.info("No hourly scores for this day.")
                continue

            if best["excluded_thunder"]:
                st.warning(
                    f"Thunderstorms are in the model forecast for {best['excluded_thunder']} "
                    "hour(s) today. Those hours are never recommended. Check radar and stay "
                    "off the water."
                )
            st.markdown(
                f"**Feeding:** avg {summ['avg_feeding']}% ({summ['avg_label']}), "
                f"peak {summ['peak_feeding']}%"
            )
            st.markdown("**Best times**")
            if best["flat"]:
                st.markdown("- Every hour scores about the same.")
            elif not best["ranges"]:
                st.markdown("- No hour is recommended.")
            for r in best["ranges"]:
                when = fmt_hour(r["start"], loc_tz, now_utc)
                if r["hours"] > 1:
                    when += f" to {fmt_hour(r['end'], loc_tz, now_utc)}"
                why = ", ".join(r["drivers"]) or "no single factor stands out"
                st.markdown(f"- **{when}**: {r['peak']}% ({r['label']}); {why}")

            with st.expander("Hour-by-hour conditions"):
                st.dataframe(_hour_table(win, fresh, loc_tz, now_utc),
                             width="stretch", hide_index=True)

    notes = [
        "Daily weather is from Open-Meteo; feeding scores use the same heuristic as the main page.",
        f"Moon phase is held at today's value ({moon_phase}) for the whole week.",
    ]
    if not fresh:
        notes.append(
            "Tide in the scores comes from NOAA predictions where available; hours past the "
            "predictions loaded have no tide factor. Wave height is a model value."
        )
    notes.append(
        f"Forecast skill drops after about 3 to 5 days, so treat days 5 to 7 as a rough trend. "
        f"Your browser time zone is {tz_name}."
    )
    st.caption(" ".join(notes))
