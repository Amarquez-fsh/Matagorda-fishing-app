"""HTTP layer.

* Requests are retried a few times when the failure looks temporary (timeout, dropped
  connection, HTTP 429 rate limit, HTTP 5xx). Real errors (bad request, API error body) are not.
* Successful responses are cached by Streamlit. Failures are never cached, so the next run
  tries again.
* If a refresh still fails, the last good response for the same request is returned instead of
  nothing, but only if it is recent, and the page is told so it can say how old it is. This is
  real data with its age shown, never a made-up default.
"""
from __future__ import annotations

import random
import threading
import time
from typing import Any
from urllib.parse import urlparse

import requests
import streamlit as st

MAX_ATTEMPTS = 3
DEADLINE_S = 20.0            # stop retrying once this much time has gone by
TIMEOUT = (5, 10)            # connect, read (seconds) per attempt
MAX_RETRY_AFTER_S = 5.0
MAX_STALE_S = 3 * 3600       # how old a fallback response may be
MAX_STALE_DAILY_S = 7 * 86400
_MAX_KEPT = 300

_sleep = time.sleep          # replaced in tests
_lock = threading.Lock()
_last_good: dict[tuple, tuple[float, Any]] = {}
_tls = threading.local()     # per-session (per script thread) list of stale-data notes

_HOST_NAMES = {
    "api.open-meteo.com": "Weather", "marine-api.open-meteo.com": "Ocean model",
    "archive-api.open-meteo.com": "Weather history", "geocoding-api.open-meteo.com": "Place search",
    "api.tidesandcurrents.noaa.gov": "NOAA tides", "www.ndbc.noaa.gov": "NOAA buoy",
}


def _status(e: Exception) -> int | None:
    resp = getattr(e, "response", None)
    return getattr(resp, "status_code", None)


def _transient(e: Exception) -> bool:
    if isinstance(e, (requests.ConnectionError, requests.Timeout)):
        return True
    code = _status(e)
    return isinstance(e, requests.HTTPError) and code is not None and (code == 429 or code >= 500)


def _delay(e: Exception, attempt: int) -> float:
    ra = getattr(getattr(e, "response", None), "headers", None) or {}
    try:
        return min(MAX_RETRY_AFTER_S, float(ra.get("Retry-After")))
    except (TypeError, ValueError):
        return 0.7 * (2 ** attempt) + random.uniform(0, 0.3)


def _request(url: str, params: dict[str, str] | None, *, text: bool = False) -> Any:
    start = time.monotonic()
    for attempt in range(MAX_ATTEMPTS):
        try:
            r = requests.get(url, params=params, timeout=TIMEOUT) if params is not None \
                else requests.get(url, timeout=TIMEOUT)
            r.raise_for_status()
            if text:
                return r.text
            j = r.json()
            if isinstance(j, dict) and j.get("error"):
                err = j["error"]
                msg = err.get("message") if isinstance(err, dict) else j.get("reason", err)
                raise RuntimeError(str(msg))
            return j
        except Exception as e:
            d = _delay(e, attempt)
            if (not _transient(e) or attempt == MAX_ATTEMPTS - 1
                    or time.monotonic() - start + d > DEADLINE_S):
                raise
            _sleep(d)


def fetch_json(url: str, params: tuple[tuple[str, str], ...]) -> dict[str, Any]:
    return _request(url, dict(params))


# ---- stale-data notes (shown by the page) ---------------------------------------------
def reset_stale() -> None:
    _tls.notes = {}


def _note_stale(url: str, fetched: float) -> None:
    name = _HOST_NAMES.get(urlparse(url).netloc, urlparse(url).netloc)
    notes = getattr(_tls, "notes", None)
    if notes is None:
        notes = _tls.notes = {}
    notes[name] = min(notes.get(name, fetched), fetched)


def stale_notes() -> list[str]:
    """e.g. ['Weather from 42 min ago', 'NOAA tides from 3 h ago'] for this page run."""
    out = []
    for name, t in sorted((getattr(_tls, "notes", None) or {}).items()):
        mins = max(1, int((time.time() - t) / 60))
        out.append(f"{name} from {mins} min ago" if mins < 120 else f"{name} from {mins // 60} h ago")
    return out


def _remember(key: tuple, fetched: float, value: Any) -> None:
    with _lock:
        _last_good[key] = (fetched, value)
        while len(_last_good) > _MAX_KEPT:
            _last_good.pop(next(iter(_last_good)))


def _recall(key: tuple, max_age: float) -> tuple[float, Any] | None:
    with _lock:
        hit = _last_good.get(key)
    return hit if hit and time.time() - hit[0] <= max_age else None


def clear_last_good() -> None:
    with _lock:
        _last_good.clear()


@st.cache_data(ttl=1800, show_spinner=False)
def _cached(url: str, params: tuple[tuple[str, str], ...]) -> tuple[float, dict[str, Any]]:
    return time.time(), fetch_json(url, params)


@st.cache_data(ttl=86400, show_spinner=False)
def _cached_daily(url: str, params: tuple[tuple[str, str], ...]) -> tuple[float, dict[str, Any]]:
    return time.time(), fetch_json(url, params)


def _with_fallback(fn, url, params, max_age, allow_stale):
    key = (url, params)
    try:
        fetched, j = fn(url, params)
    except Exception:
        hit = _recall(key, max_age) if allow_stale else None
        if hit is None:
            raise
        _note_stale(url, hit[0])
        return hit[1]
    _remember(key, fetched, j)
    return j


def get_json(url: str, params: tuple[tuple[str, str], ...], *, allow_stale: bool = True) -> dict[str, Any]:
    """Cached GET with retries. On a failed refresh it returns the last good response
    (if under 3 hours old) and records a note; otherwise it raises. Pass allow_stale=False
    where old data must never be used (e.g. conditions saved with a catch)."""
    return _with_fallback(_cached, url, params, MAX_STALE_S, allow_stale)


def get_json_daily(url: str, params: tuple[tuple[str, str], ...]) -> dict[str, Any]:
    """Same, cached for a day (station lists change rarely); fallback up to a week old."""
    return _with_fallback(_cached_daily, url, params, MAX_STALE_DAILY_S, True)


@st.cache_data(ttl=600, show_spinner=False)
def get_text(url: str) -> str:
    return _request(url, None, text=True)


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
