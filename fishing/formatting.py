"""Display formatting helpers and viewer time-zone detection."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import streamlit as st




def fmt_or_unavail(val: float | None, unit: str, fmt: str = ".1f") -> str:
    if val is None:
        return "Unavailable"
    return f"{format(val, fmt)} {unit}".strip()


def fmt_duration(minutes: float) -> str:
    m = int(round(minutes))
    h, mm = divmod(m, 60)
    return f"{h}h {mm:02d}m" if h else f"{mm}m"


def fmt_local(dt: datetime | None, tz: Any) -> str:
    if dt is None:
        return "n/a"
    return dt.astimezone(tz).strftime("%I:%M %p").lstrip("0")


def fmt_hour(dt: datetime, tz: Any, ref: datetime | None = None) -> str:
    """'5 PM'. If `ref` (e.g. now) falls on a different local calendar day, add the weekday
    ('Thu 1 AM') so a window that crosses midnight stays unambiguous."""
    local = dt.astimezone(tz)
    text = local.strftime("%I %p").lstrip("0")
    if ref is not None and local.date() != ref.astimezone(tz).date():
        text = f"{local:%a} {text}"
    return text


def viewer_tz() -> tuple[Any, str]:
    """The viewer's browser time zone if Streamlit exposes it, else UTC."""
    try:
        name = st.context.timezone
        if name:
            return ZoneInfo(name), str(name)
    except Exception:
        pass
    return timezone.utc, "UTC"
