"""Saltwater/freshwater zone checks and species-to-water-type compatibility."""
from __future__ import annotations

from typing import Any

import requests
import streamlit as st

from . import net
from .constants import MARINE_URL
from .geo import offset_nm
from .models import SpeciesProfile


@st.cache_data(ttl=1800, show_spinner=False)
def marine_probe_cached(lat: float, lon: float) -> str:
    """'data' if the marine model has wave data at/near the point, 'none' if not.
    Raises (so nothing is cached) when the answer could not be determined."""
    pts = [(lat, lon)] + [offset_nm(lat, lon, 1.5, b) for b in (0.0, 90.0, 180.0, 270.0)]
    uncertain = False
    for p_lat, p_lon in pts:
        try:
            j = net.api_current(MARINE_URL, p_lat, p_lon, ["wave_height"])
            if (j.get("current") or {}).get("wave_height") is not None:
                return "data"
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code == 400:
                continue  # the API rejects points with no marine data
            uncertain = True
        except Exception:
            uncertain = True
    if uncertain:
        raise RuntimeError("could not verify marine data")
    return "none"


ZONE_COMPAT: dict[str, set[str]] = {
    "Inshore": {"Bay / Inshore", "Nearshore"},
    "Nearshore": {"Nearshore", "Offshore / Pelagic"},
    "Offshore / Pelagic": {"Offshore / Pelagic", "Nearshore"},
    "Freshwater": {"Freshwater / Inland"},
}


SALTWATER_ZONES = ["Bay / Inshore", "Nearshore", "Offshore / Pelagic"]


def zone_matches(profile: SpeciesProfile, zone_type: str) -> bool:
    return zone_type in ZONE_COMPAT.get(profile.category, {zone_type})


def check_zone(
    lat: float, lon: float, mode: str, saltwater_zone: str, force_salt: bool
) -> dict[str, Any]:
    """Decide whether to show saltwater results. The water-type (bay/nearshore/offshore)
    is chosen by the user. The app does not guess it from hard-coded coordinates."""
    if mode == "Freshwater Mode":
        return {"ok": True, "zone": "Freshwater / Inland", "level": "info",
                "msg": f"Freshwater mode near ({lat:.4f}, {lon:.4f})."}
    try:
        probe = marine_probe_cached(round(lat, 4), round(lon, 4))
    except Exception:
        probe = "unknown"
    if probe == "data":
        return {"ok": True, "zone": saltwater_zone, "level": "success",
                "msg": f"Marine model data found near ({lat:.4f}, {lon:.4f}). "
                       f"Using the water type you selected: {saltwater_zone}."}
    if force_salt:
        return {"ok": True, "zone": saltwater_zone, "level": "warning",
                "msg": "No marine model data confirmed here. Continuing as saltwater "
                       f"({saltwater_zone}) because you chose to override. Wave, current "
                       "and sea-temperature readings may be unavailable."}
    if probe == "unknown":
        return {"ok": True, "zone": saltwater_zone, "level": "warning",
                "msg": "Could not verify whether this point is saltwater (the marine "
                       f"service did not answer). Continuing as {saltwater_zone}."}
    return {"ok": False, "zone": saltwater_zone, "level": "warning",
            "msg": f"No marine model data near ({lat:.4f}, {lon:.4f}). This may be inland, "
                   "or a bay/estuary too small for the model grid. If you are on saltwater, "
                   "tick 'Treat as saltwater anyway' in the sidebar."}
