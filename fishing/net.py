"""HTTP layer. Cached fetch helpers that raise on failure so failures are never cached."""
from __future__ import annotations

from typing import Any

import requests
import streamlit as st




def fetch_json(url: str, params: tuple[tuple[str, str], ...]) -> dict[str, Any]:
    r = requests.get(url, params=dict(params), timeout=10)
    r.raise_for_status()
    j = r.json()
    if isinstance(j, dict) and j.get("error"):
        err = j["error"]
        msg = err.get("message") if isinstance(err, dict) else j.get("reason", err)
        raise RuntimeError(str(msg))
    return j


@st.cache_data(ttl=1800, show_spinner=False)
def get_json(url: str, params: tuple[tuple[str, str], ...]) -> dict[str, Any]:
    """Cached GET. It raises on any failure, and Streamlit never caches an exception,
    so a failed request is retried on the next run instead of being remembered."""
    return fetch_json(url, params)


@st.cache_data(ttl=86400, show_spinner=False)
def get_json_daily(url: str, params: tuple[tuple[str, str], ...]) -> dict[str, Any]:
    """Same as get_json but cached for a day (station lists change rarely)."""
    return fetch_json(url, params)


@st.cache_data(ttl=600, show_spinner=False)
def get_text(url: str) -> str:
    r = requests.get(url, timeout=12)
    r.raise_for_status()
    return r.text


def api_current(
    url: str,
    lat: float,
    lon: float,
    variables: list[str],
    extra: dict[str, str] | None = None,
) -> dict[str, Any]:
    params = {
        "latitude": f"{lat:.4f}",
        "longitude": f"{lon:.4f}",
        "current": ",".join(variables),
        "timezone": "GMT",
    }
    if extra:
        params.update(extra)
    return get_json(url, tuple(sorted(params.items())))


def short_err(e: Exception) -> str:
    msg = str(e).strip().splitlines()[0] if str(e).strip() else ""
    return f"{type(e).__name__}: {msg}"[:140]
