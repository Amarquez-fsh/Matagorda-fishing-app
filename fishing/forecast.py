"""Forecast view logic: hour-by-hour feeding scores, 3/6/12 h window summaries, best times.

Pure functions: no UI and no network. Inputs are the hourly model-forecast rows
(`weather.forecast_hours`) and the NOAA high/low tide events (`noaa.fetch_tide_events`), so
this view reuses the data the rest of the app already fetched. Every hour is scored by the
same `scoring.feeding_score` that drives the current-conditions "Feeding" figure.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from .astro import sun_summary
from .models import SpeciesProfile
from .noaa import TideEvent, tide_state_at
from .scoring import feeding_label, feeding_score

WINDOWS = (3, 6, 12)

# An hour counts as a "best time" if it scores within this many points of the window's peak.
# 3 is the smallest single bump in the feeding score (cloud cover, new/full moon), so hours
# that differ from the peak only by one such bump are treated as tied with it.
NEAR_PEAK = 3


def hourly_feeding(
    profile: SpeciesProfile,
    hours: list[dict[str, Any]],
    *,
    lat: float,
    lon: float,
    moon_phase: str,
    tide_events: list[TideEvent] | None,
) -> list[dict[str, Any]]:
    """Add light window, tide stage and feeding score to each forecast hour.

    Tide: from NOAA predictions at that hour. With no predictions (freshwater, or NOAA
    unavailable) tide is left out of the score and `tide_state` is None. It is never
    guessed, and a manual "right now" tide choice is never projected onto future hours.
    Light: computed from the sun's position at that hour.
    """
    rows: list[dict[str, Any]] = []
    for h in hours:
        light = sun_summary(lat, lon, h["time"])["window"]
        tide_state: str | None = None
        tide_cycle: str | None = None
        if tide_events:
            try:
                t = tide_state_at(tide_events, h["time"])
                tide_state, tide_cycle = t["state"], t["cycle"]
            except RuntimeError:  # predictions do not cover this hour: leave tide out
                pass
        score = feeding_score(
            profile,
            tide_state=tide_state or "N/A",
            tide_cycle=tide_cycle or "N/A",
            light_window=light,
            moon_phase=moon_phase,
            cloud_pct=h["cloud_pct"],
            precip_in=h["precip_in"],
            wind_mph=h["wind_mph"],
        )
        rows.append(
            {**h, "light_window": light, "tide_state": tide_state, "tide_cycle": tide_cycle,
             "feeding": score, "label": feeding_label(score)}
        )
    return rows


def window_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Headline numbers for one window (rows already cut to the window's length)."""
    scores = [r["feeding"] for r in rows]
    speeds = [r["wind_mph"] for r in rows if r["wind_mph"] is not None]
    gusts = [r["gust_mph"] for r in rows if r["gust_mph"] is not None]
    rain = [r["precip_in"] for r in rows if r["precip_in"] is not None]
    avg = round(sum(scores) / len(scores)) if scores else None
    return {
        "hours": len(rows),
        "avg_feeding": avg,
        "avg_label": None if avg is None else feeding_label(avg),
        "peak_feeding": max(scores) if scores else None,
        "max_wind_mph": round(max(speeds), 0) if speeds else None,
        "max_gust_mph": round(max(gusts), 0) if gusts else None,
        "rain_in": round(sum(rain), 2) if rain else None,
        "thunder_hours": sum(1 for r in rows if r["thunder"] is True),
    }


def _drivers(row: dict[str, Any]) -> list[str]:
    """Hour-specific reasons behind a score (what can differ from one hour to the next)."""
    out: list[str] = []
    if row["tide_state"] in ("Incoming", "Outgoing"):
        out.append(f"{row['tide_state'].lower()} tide")
    light = row["light_window"]
    if light == "Dawn / Civil Twilight":
        out.append("dawn light")
    elif light == "Dusk / Civil Twilight":
        out.append("dusk light")
    elif light == "Night":
        out.append("night")
    if row["cloud_pct"] is not None and row["cloud_pct"] >= 70.0:
        out.append("heavy cloud")
    return out


def best_times(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The best hours in a window (rows already cut to the window), merged into time ranges.

    A best hour scores within NEAR_PEAK points of the window's peak, so hours that tie are
    all shown and none is dropped by an arbitrary tie-break. Hours with thunderstorms in the
    model forecast are never recommended (and never set the peak), whatever their score.
    If every eligible hour qualifies, nothing is singled out (`flat`), so the view never
    pretends one hour beats another when it doesn't.
    """
    eligible = [r for r in rows if r["thunder"] is not True]
    out: dict[str, Any] = {
        "ranges": [], "flat": False, "eligible": len(eligible),
        "excluded_thunder": len(rows) - len(eligible),
    }
    if not eligible:
        return out
    peak = max(r["feeding"] for r in eligible)
    chosen = [r for r in eligible if r["feeding"] >= peak - NEAR_PEAK]
    if len(eligible) > 1 and len(chosen) == len(eligible):
        out["flat"] = True
        return out

    groups: list[list[dict[str, Any]]] = []
    for r in chosen:
        if groups and r["time"] - groups[-1][-1]["time"] == timedelta(hours=1):
            groups[-1].append(r)
        else:
            groups.append([r])
    for g in groups:
        drivers: list[str] = []
        for r in g:
            drivers += [d for d in _drivers(r) if d not in drivers]
        top = max(r["feeding"] for r in g)
        out["ranges"].append(
            {"start": g[0]["time"], "end": g[-1]["time"], "hours": len(g), "peak": top,
             "label": feeding_label(top), "drivers": drivers}
        )
    return out
