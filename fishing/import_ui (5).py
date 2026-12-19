"""Import coordinates from CSV / Excel as spots, with automatic structure detection.

Flow: upload -> map columns -> auto-detect structure type -> ask about anything
unrecognised (pick an existing type or add a new one) -> preview -> import.
"""
from __future__ import annotations

import difflib
import json
import math
import re
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
CUSTOM_TYPES_FILE = DATA_DIR / "custom_structure_types.json"
IMPORTED_SPOTS_FILE = DATA_DIR / "imported_spots.json"

UNSPECIFIED = "Unspecified"

# type -> keywords that identify it in a type column, spot name or notes
BUILTIN_STRUCTURES: dict[str, list[str]] = {
    "Jetty": ["jetty", "jetties", "rock pile", "riprap", "rip rap", "breakwater", "groin"],
    "Artificial reef": ["artificial reef", "reef ball", "reef balls", "liberty ship", "reef"],
    "Oyster reef": ["oyster reef", "oyster bed", "oyster bar", "shell reef", "oysters"],
    "Wreck": ["wreck", "shipwreck", "sunken", "barge"],
    "Drop-off": ["drop off", "dropoff", "ledge", "break line", "shelf"],
    "Channel": ["channel", "ship channel", "cut channel"],
    "Flat": ["flat", "flats", "shallows"],
    "Grass bed": ["grass", "seagrass", "grass bed", "grass flat"],
    "Pass": ["pass", "inlet", "cut", "gut"],
    "Pier": ["pier", "dock", "docks", "wharf", "marina"],
    "Platform": ["platform", "rig", "oil rig", "gas platform"],
    "Bridge": ["bridge", "causeway", "trestle"],
    "Creek mouth": ["creek mouth", "bayou mouth", "river mouth", "drain", "outflow"],
    "Shoreline": ["shoreline", "bank", "beach", "surf", "shore"],
    "Point": ["point", "spit", "peninsula"],
    "Brush pile": ["brush pile", "timber", "stump", "stumps", "laydown", "fish attractor"],
    "Weed line": ["weed line", "weedline", "weeds", "lily pad", "lily pads", "vegetation"],
    "Rip": ["rip", "current seam", "tide line", "seam"],
}

_LAT_NAMES = {"lat", "latitude", "lat dd", "latitude dd", "y"}
_LON_NAMES = {"lon", "lng", "long", "longitude", "lon dd", "longitude dd", "x"}
_COMBINED_NAMES = {"coordinates", "coordinate", "coords", "location", "latlon", "lat lon",
                   "lat long", "gps", "position", "latlong"}
_NAME_NAMES = {"name", "spot", "spot name", "title", "label", "waypoint", "wpt", "id"}
_TYPE_NAMES = {"structure", "structure type", "type", "habitat", "category", "feature", "kind"}
_NOTE_NAMES = {"notes", "note", "description", "comment", "comments", "desc", "remarks"}

NONE_OPT = "(none)"


# ---------- STRUCTURE TYPE STORAGE ----------

def _load_custom() -> list[str]:
    try:
        return list(json.loads(CUSTOM_TYPES_FILE.read_text()))
    except Exception:
        return []


def get_structure_types() -> list[str]:
    """Built-in + user-added structure types. Use this for any structure dropdown in the app."""
    out, seen = [], set()
    for t in list(BUILTIN_STRUCTURES) + _load_custom():
        if t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out


def add_structure_type(name: str) -> str:
    name = " ".join(name.split()).strip()
    if not name:
        return UNSPECIFIED
    for t in get_structure_types():
        if t.lower() == name.lower():
            return t
    custom = _load_custom() + [name]
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CUSTOM_TYPES_FILE.write_text(json.dumps(custom, indent=2))
    return name


# ---------- TEXT MATCHING ----------

def _norm(s: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(s).lower()).strip()


def _singular(s: str) -> str:
    return s[:-1] if len(s) > 3 and s.endswith("s") and not s.endswith("ss") else s


def _alias_table() -> list[tuple[str, str]]:
    pairs = []
    for t in get_structure_types():
        pairs.append((_norm(t), t))
        for a in BUILTIN_STRUCTURES.get(t, []):
            pairs.append((_norm(a), t))
    pairs.sort(key=lambda p: len(p[0]), reverse=True)  # "oyster reef" beats "reef"
    return pairs


def _match_in_text(text: str) -> str | None:
    n = f" {_norm(text)} "
    for alias, t in _alias_table():
        if alias and f" {alias} " in n:
            return t
    return None


def _match_type_label(raw: str) -> str | None:
    n = _norm(raw)
    if not n:
        return None
    for t in get_structure_types():
        if _singular(_norm(t)) == _singular(n):
            return t
    hit = _match_in_text(raw)
    if hit:
        return hit
    names = {_norm(t): t for t in get_structure_types()}
    close = difflib.get_close_matches(n, list(names), n=1, cutoff=0.85)
    return names[close[0]] if close else None


# ---------- COORDINATE PARSING ----------

def _parse_coord(v: Any) -> float | None:
    """Handles 29.31, '-94.78', '29.31 N', '94 46.8 W', and 29°18'30\"N."""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    s = str(v).strip()
    nums = re.findall(r"\d+(?:\.\d+)?", s)
    if not nums or len(nums) > 3:
        return None
    parts = [float(x) for x in nums]
    val = parts[0] + (parts[1] / 60 if len(parts) > 1 else 0) + (parts[2] / 3600 if len(parts) > 2 else 0)
    if s.startswith("-") or re.search(r"[SsWw]\s*$", s):
        val = -val
    return val


def _split_combined(v: Any) -> tuple[float | None, float | None]:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None, None
    s = str(v).strip()
    parts = [p for p in re.split(r"[,;|\t]", s) if p.strip()]
    if len(parts) != 2:
        parts = re.split(r"\s+", s)
        if len(parts) != 2:
            return None, None
    return _parse_coord(parts[0]), _parse_coord(parts[1])


def _guess(cols: list[str], names: set[str]) -> str:
    for c in cols:
        if _norm(c) in names:
            return c
    return NONE_OPT


# ---------- FILE READING ----------

def _read_upload(up) -> pd.DataFrame | None:
    ext = up.name.lower().rsplit(".", 1)[-1]
    try:
        if ext == "csv":
            for enc in ("utf-8-sig", "latin-1"):
                try:
                    up.seek(0)
                    return pd.read_csv(up, sep=None, engine="python", dtype=str, encoding=enc)
                except UnicodeDecodeError:
                    continue
            return None
        xl = pd.ExcelFile(up)
        sheet = xl.sheet_names[0]
        if len(xl.sheet_names) > 1:
            sheet = st.selectbox("Sheet", xl.sheet_names, key=f"imp_sheet_{up.name}")
        return xl.parse(sheet, dtype=str)
    except ImportError as e:
        st.error(f"Missing library for this file type: {e}. For Excel install openpyxl "
                 "(.xlsx) or xlrd (.xls).")
    except Exception as e:
        st.error(f"Could not read that file: {e}")
    return None


# ---------- SPOT STORAGE (ADAPTER) ----------

def load_imported_spots() -> list[dict[str, Any]]:
    try:
        return list(json.loads(IMPORTED_SPOTS_FILE.read_text()))
    except Exception:
        return []


def _valid_point(lat: Any, lon: Any) -> bool:
    try:
        la, lo = float(lat), float(lon)
    except (TypeError, ValueError):
        return False
    return math.isfinite(la) and math.isfinite(lo) and -90 <= la <= 90 and -180 <= lo <= 180


def save_spots(spots: list[dict[str, Any]]) -> tuple[int, int, int]:
    """Save imported spots to the same table as hand-marked spots (catchlog.marked_spots), so
    they appear on the Conditions map and the catch-log map. list_spots() applies no filter
    (no active / water-type column on that table), so every saved row is shown.

    Each row is checked first: a real, in-range, non-null lat/lon, plus a name and structure
    (the table requires a structure). Source metadata goes in the notes as
    "[Imported from <file>]" because the table has no source column; today.spot_source reads
    it back. Returns (added, skipped duplicates, skipped invalid). Raises if the database
    cannot be reached; the caller shows the error."""
    from fishing import catchlog

    seen = {(round(float(s["lat"]), 5), round(float(s["lon"]), 5), (s.get("name") or "").lower())
            for s in catchlog.list_spots() if _valid_point(s.get("lat"), s.get("lon"))}
    added = dupes = invalid = 0
    for s in spots:
        name = str(s.get("name") or "").strip()
        structure = str(s.get("structure") or "").strip() or UNSPECIFIED
        if not name or not _valid_point(s.get("lat"), s.get("lon")):
            invalid += 1
            continue
        lat, lon = float(s["lat"]), float(s["lon"])
        key = (round(lat, 5), round(lon, 5), name.lower())
        if key in seen:
            dupes += 1
            continue
        seen.add(key)
        note = (s.get("notes") or "").strip()
        tag = f"[Imported from {s['source']}]" if s.get("source") else "[Imported from file]"
        catchlog.add_spot(name=name, structure=structure, lat=lat, lon=lon, faces=None,
                          notes=f"{note} {tag}" if note else tag)
        added += 1
    return added, dupes, invalid


# ---------- PAGE ----------

_TEMPLATE = (
    "name,latitude,longitude,structure,notes\n"
    "North jetty tip,29.3441,-94.7260,Jetty,Falling tide\n"
    "Pipeline crossing,29.2870,-94.8012,,\n"
)


def render_import_page() -> None:
    st.markdown("### Import spots from CSV / Excel")
    st.caption(
        "Upload a file of coordinates. Columns are detected automatically, structure types "
        "are matched from a type column or the spot name/notes, and anything unrecognised "
        "is yours to assign or add as a new type."
    )
    st.download_button("Download CSV template", _TEMPLATE, "spots_template.csv", "text/csv")

    up = st.file_uploader("CSV or Excel file", type=["csv", "xlsx", "xls"], key="imp_file")
    if up is None:
        return
    df = _read_upload(up)
    if df is None or df.empty:
        if df is not None:
            st.warning("The file has no rows.")
        return
    df = df.dropna(how="all").reset_index(drop=True)
    cols = [str(c) for c in df.columns]
    df.columns = cols
    fkey = f"{up.name}_{up.size}"

    # ---- column mapping ----
    st.markdown("#### 1. Columns")
    lat_g, lon_g = _guess(cols, _LAT_NAMES), _guess(cols, _LON_NAMES)
    comb_g = _guess(cols, _COMBINED_NAMES)
    use_combined = lat_g == NONE_OPT and lon_g == NONE_OPT and comb_g != NONE_OPT
    layout = st.radio(
        "Coordinates are in",
        ["Separate latitude / longitude columns", "One column (e.g. 29.31, -94.78)"],
        index=1 if use_combined else 0, horizontal=True, key=f"imp_layout_{fkey}",
    )
    opts = [NONE_OPT] + cols
    m1, m2, m3, m4 = st.columns(4)
    if layout.startswith("Separate"):
        lat_c = m1.selectbox("Latitude", opts, index=opts.index(lat_g), key=f"imp_lat_{fkey}")
        lon_c = m2.selectbox("Longitude", opts, index=opts.index(lon_g), key=f"imp_lon_{fkey}")
        comb_c = NONE_OPT
        if NONE_OPT in (lat_c, lon_c):
            st.info("Pick the latitude and longitude columns to continue.")
            st.dataframe(df.head(10), width="stretch")
            return
    else:
        comb_c = m1.selectbox("Coordinate column", opts, index=opts.index(comb_g),
                              key=f"imp_comb_{fkey}")
        lat_c = lon_c = NONE_OPT
        if comb_c == NONE_OPT:
            st.info("Pick the coordinate column to continue.")
            st.dataframe(df.head(10), width="stretch")
            return
    name_c = m3.selectbox("Spot name", opts, index=opts.index(_guess(cols, _NAME_NAMES)),
                          key=f"imp_name_{fkey}")
    type_c = m4.selectbox("Structure type", opts, index=opts.index(_guess(cols, _TYPE_NAMES)),
                          key=f"imp_type_{fkey}")
    note_c = st.selectbox("Notes", opts, index=opts.index(_guess(cols, _NOTE_NAMES)),
                          key=f"imp_note_{fkey}")

    # ---- parse rows ----
    recs: list[dict[str, Any]] = []
    bad = 0
    for i, row in df.iterrows():
        if comb_c != NONE_OPT:
            la, lo = _split_combined(row[comb_c])
        else:
            la, lo = _parse_coord(row[lat_c]), _parse_coord(row[lon_c])
        if la is not None and lo is not None and not (-90 <= la <= 90) and (-90 <= lo <= 90):
            la, lo = lo, la  # lat/lon swapped
        if la is None or lo is None or not (-90 <= la <= 90 and -180 <= lo <= 180):
            bad += 1
            continue
        get = lambda c: "" if c == NONE_OPT or pd.isna(row[c]) else str(row[c]).strip()
        recs.append(
            {
                "name": get(name_c) or f"Imported spot {i + 1}",
                "lat": la, "lon": lo,
                "raw_type": get(type_c), "notes": get(note_c),
            }
        )
    if not recs:
        st.error("No valid coordinates found with these column choices.")
        return
    if bad:
        st.warning(f"{bad} row(s) skipped: missing or invalid coordinates.")

    if all(r["lon"] > 0 for r in recs) and st.checkbox(
        "All longitudes are positive. Treat them as West (make negative)?",
        key=f"imp_west_{fkey}",
        help="Common when a file drops the minus sign. US coordinates need a negative longitude.",
    ):
        for r in recs:
            r["lon"] = -abs(r["lon"])

    # ---- structure detection ----
    st.markdown("#### 2. Structure types")
    for r in recs:
        if r["raw_type"]:
            r["structure"] = _match_type_label(r["raw_type"])
            r["how"] = "type column"
        else:
            r["structure"] = _match_in_text(f"{r['name']} {r['notes']}")
            r["how"] = "name / notes"
        if r["structure"] is None:
            r["how"] = "needs your input"

    types = get_structure_types()
    new_types: dict[str, str] = {}  # raw label -> new type name to create

    labeled: dict[str, list[dict]] = {}
    unlabeled: list[dict] = []
    for r in recs:
        if r["structure"] is None:
            (labeled.setdefault(r["raw_type"], []) if r["raw_type"] else unlabeled).append(r)

    auto = len(recs) - sum(len(v) for v in labeled.values()) - len(unlabeled)
    st.success(f"{auto} of {len(recs)} spots matched automatically.")

    for label, group in labeled.items():
        add_opt = f"➕ Add as new type"
        choice_opts = [add_opt] + types + [UNSPECIFIED]
        c1, c2 = st.columns([2, 2])
        choice = c1.selectbox(
            f"“{label}” ({len(group)} spot{'s' if len(group) > 1 else ''}) isn't a known type",
            choice_opts, key=f"imp_map_{fkey}_{label}",
        )
        if choice == add_opt:
            nm = c2.text_input("New type name", value=label.strip().title(),
                               key=f"imp_new_{fkey}_{label}")
            new_types[label] = nm
            for r in group:
                r["structure"] = nm.strip() or UNSPECIFIED
        else:
            for r in group:
                r["structure"] = choice

    if unlabeled:
        st.markdown(f"**{len(unlabeled)} spot(s) have no type I can detect.** Choose one per row:")
        edit_df = pd.DataFrame(
            {"Name": [r["name"] for r in unlabeled],
             "Lat": [round(r["lat"], 5) for r in unlabeled],
             "Lon": [round(r["lon"], 5) for r in unlabeled],
             "Structure": [UNSPECIFIED] * len(unlabeled)}
        )
        edited = st.data_editor(
            edit_df, hide_index=True, width="stretch", key=f"imp_edit_{fkey}",
            disabled=["Name", "Lat", "Lon"],
            column_config={"Structure": st.column_config.SelectboxColumn(
                "Structure", options=types + [UNSPECIFIED], required=True)},
        )
        for r, choice in zip(unlabeled, edited["Structure"]):
            r["structure"] = choice

    with st.expander("Need a type that isn't listed? Add it here"):
        nt = st.text_input("New structure type", key=f"imp_adhoc_{fkey}")
        if st.button("Add type", key=f"imp_adhoc_btn_{fkey}") and nt.strip():
            add_structure_type(nt)
            st.rerun()

    # ---- preview + import ----
    st.markdown("#### 3. Preview & import")
    preview = pd.DataFrame(
        [{"Name": r["name"], "Structure": r["structure"], "Lat": round(r["lat"], 5),
          "Lon": round(r["lon"], 5), "Matched from": r["how"], "Notes": r["notes"]}
         for r in recs]
    )
    st.dataframe(preview, width="stretch", hide_index=True)
    st.map(pd.DataFrame({"lat": [r["lat"] for r in recs], "lon": [r["lon"] for r in recs]}))

    if st.button(f"Import {len(recs)} spots", type="primary", key=f"imp_go_{fkey}"):
        created = []
        for label, nm in new_types.items():
            if nm.strip() and nm.strip() not in types:
                created.append(add_structure_type(nm))
        spots = [
            {"name": r["name"], "lat": r["lat"], "lon": r["lon"],
             "structure": r["structure"] or UNSPECIFIED, "notes": r["notes"],
             "source": up.name}
            for r in recs
        ]
        try:
            added, skipped, invalid = save_spots(spots)
        except Exception as e:
            st.error("Could not save to the database, so nothing was imported. Check "
                     f"DATABASE_URL in your secrets. Details: {str(e).splitlines()[0][:300]}")
            return
        msg = f"Imported {added} spot(s)."
        if skipped:
            msg += f" Skipped {skipped} duplicate(s)."
        if invalid:
            msg += f" Skipped {invalid} row(s) with no valid location or name."
        if created:
            msg += f" Added new structure type(s): {', '.join(sorted(set(created)))}."
        st.success(msg)
