"""Photo handling: EXIF location/time, image normalising, and species suggestion.

EXIF GPS is present only if the phone saved it. iPhone Safari/Photos can strip location when
a photo is shared or uploaded unless 'Location' is switched on in the share options, so the UI
always lets the person correct the location.

Species suggestion uses Claude vision. Set ANTHROPIC_API_KEY (and optionally CATCH_ID_MODEL).
Without a key the species is simply picked by hand.
"""
from __future__ import annotations

import base64
import io
import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any

import requests
from PIL import Image, ImageOps

try:  # optional: lets iPhone HEIC uploads open
    import pillow_heif  # type: ignore

    pillow_heif.register_heif_opener()
except Exception:
    pass

API_URL = "https://api.anthropic.com/v1/messages"
MODEL = os.environ.get("CATCH_ID_MODEL", "claude-sonnet-5-5")


def _dms(vals: Any, ref: Any) -> float:
    d, m, s = (float(x) for x in vals)
    deg = d + m / 60.0 + s / 3600.0
    return -deg if str(ref).upper().startswith(("S", "W")) else deg


def read_exif(data: bytes) -> dict[str, Any]:
    """Return lat, lon, taken_utc (aware, or None), taken_naive_local (or None), time_src."""
    out: dict[str, Any] = {"lat": None, "lon": None, "taken_utc": None,
                           "taken_naive_local": None, "time_src": None}
    try:
        exif = Image.open(io.BytesIO(data)).getexif()
    except Exception:
        return out
    try:
        gps = dict(exif.get_ifd(0x8825))
    except Exception:
        gps = {}
    try:
        sub = dict(exif.get_ifd(0x8769))
    except Exception:
        sub = {}

    try:
        if 2 in gps and 4 in gps:
            lat, lon = _dms(gps[2], gps.get(1, "N")), _dms(gps[4], gps.get(3, "E"))
            if abs(lat) <= 90 and abs(lon) <= 180 and not (lat == 0 and lon == 0):
                out["lat"], out["lon"] = lat, lon
    except Exception:
        pass

    try:  # GPS timestamp is UTC and the most reliable clock
        if 29 in gps and 7 in gps:
            y, mo, d = (int(x) for x in str(gps[29]).split(":"))
            h, mi, s = (int(float(x)) for x in gps[7])
            out["taken_utc"] = datetime(y, mo, d, h, mi, s, tzinfo=timezone.utc)
            out["time_src"] = "photo GPS timestamp"
    except Exception:
        pass

    raw = sub.get(36867) or exif.get(306)  # DateTimeOriginal, else DateTime
    if raw and out["taken_utc"] is None:
        try:
            naive = datetime.strptime(str(raw)[:19], "%Y:%m:%d %H:%M:%S")
            off = sub.get(36880)  # OffsetTimeOriginal, e.g. "-06:00"
            if off:
                sign = -1 if str(off).startswith("-") else 1
                hh, mm = str(off).lstrip("+-").split(":")[:2]
                tz = timezone(sign * timedelta(hours=int(hh), minutes=int(mm)))
                out["taken_utc"] = naive.replace(tzinfo=tz).astimezone(timezone.utc)
                out["time_src"] = "photo time + UTC offset"
            else:
                out["taken_naive_local"] = naive
                out["time_src"] = "photo time (assumed your time zone)"
        except Exception:
            pass
    return out


def prepare_image(data: bytes, max_side: int = 1568) -> bytes:
    """Apply orientation, convert to RGB JPEG, cap size. Used for storage and for the AI call."""
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
    img = img.convert("RGB")
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=88)
    return buf.getvalue()


def identify_fish(jpeg: bytes, species_names: list[str]) -> dict[str, Any] | None:
    """Ask Claude which species is in the photo. Returns None if no API key is set.
    Result: {species, other_name, confidence, length_in, note} or {"error": "..."}."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        return None
    prompt = (
        "You are helping an angler log a catch. Identify the fish in the photo.\n"
        f"Choose `species` EXACTLY from this list, or \"Other\": {json.dumps(species_names)}.\n"
        "If Other, put your best common name in `other_name`.\n"
        "Only give `length_in` (inches) if a ruler, measuring board or similar reference is "
        "clearly visible; otherwise null. Do not guess size from the angler's hands.\n"
        "Reply with ONLY JSON: {\"species\": str, \"other_name\": str|null, "
        "\"confidence\": number 0-1, \"length_in\": number|null, \"note\": short str}"
    )
    body = {
        "model": MODEL,
        "max_tokens": 300,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                             "data": base64.b64encode(jpeg).decode()}},
                {"type": "text", "text": prompt},
            ],
        }],
    }
    try:
        r = requests.post(
            API_URL,
            headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                     "content-type": "application/json"},
            json=body, timeout=45,
        )
        r.raise_for_status()
        text = "".join(b.get("text", "") for b in r.json().get("content", []))
        res = json.loads(text[text.index("{"): text.rindex("}") + 1])
        if res.get("species") not in species_names:
            res["species"] = "Other"
        return res
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"[:200]}
