from __future__ import annotations

import inspect
from typing import Any

import pandas as pd
import streamlit as st
from streamlit_js_eval import get_geolocation

from fishing import catchlog

STRUCTURE_TYPES = [
    "Choose a structure type",
    "Oyster reef",
    "Channel edge / drop-off",
    "Drain / cut / gut",
    "Grass flat edge",
    "Rocks / jetty / piling",
    "Point / shoreline",
    "Shell pad",
    "Dock / pilings",
]

EDGE_FACINGS = ["Unknown", "N", "NE", "E", "SE", "S", "SW", "W", "NW"]

DEFAULT_SPOT_LAT = 28.66890
DEFAULT_SPOT_LON = -95.94310


def _save_spot_compat(
    *,
    name: str | None,
    structure: str,
    lat: float,
    lon: float,
    notes: str | None,
    edge_facing: str,
) -> None:
    fn = getattr(catchlog, "add_spot", None) or getattr(catchlog, "create_spot", None)
    if fn is None:
        raise RuntimeError("No add_spot/create_spot helper found in fishing.catchlog.")
    sig = inspect.signature(fn)
    candidates: dict[str, Any] = {
        "name": name,
        "structure": structure,
        "lat": float(lat),
        "lon": float(lon),
        "notes": notes,
        "edge_facing": edge_facing,
        "facing": edge_facing,
        "source": "import_ui",
    }
    kwargs = {k: v for k, v in candidates.items() if k in sig.parameters}
    fn(**kwargs)


def _normalize_col(df: pd.DataFrame, *aliases: str) -> str | None:
    lower_map = {str(c).strip().lower(): c for c in df.columns}
    for a in aliases:
        if a.lower() in lower_map:
            return lower_map[a.lower()]
    return None


def render_import_page() -> None:
    st.title("Add / import structure spots")
    st.caption(
        "Matches Add a structure spot: save one spot with GPS or coordinates, "
        "or upload an Excel/CSV sheet to import multiple spots."
    )

    # 1. Single-spot form matching "Add a structure spot"
    st.subheader("Add a structure spot")
    use_gps = st.checkbox("Use my current GPS location", key="import_use_gps")
    gps_lat, gps_lon = DEFAULT_SPOT_LAT, DEFAULT_SPOT_LON
    if use_gps:
        loc = get_geolocation()
        coords = (loc or {}).get("coords") if isinstance(loc, dict) else None
        if coords and "latitude" in coords and "longitude" in coords:
            gps_lat = float(coords["latitude"])
            gps_lon = float(coords["longitude"])
        else:
            st.info("Waiting for browser location permission...")

    with st.form("import_add_structure_form", clear_on_submit=True):
        structure = st.selectbox("Structure type", STRUCTURE_TYPES)
        c1, c2 = st.columns(2)
        lat = c1.number_input("Latitude", value=gps_lat, format="%.5f", step=0.0001)
        lon = c2.number_input("Longitude", value=gps_lon, format="%.5f", step=0.0001)
        name = st.text_input("Name (optional)", placeholder="e.g. Chester Island south point")
        notes = st.text_input("Notes (optional)")
        facing = st.selectbox("Which way does this edge face? (optional)", EDGE_FACINGS)
        submitted = st.form_submit_button("SAVE STRUCTURE")

    if submitted:
        if structure == "Choose a structure type":
            st.warning("Choose a structure type first.")
        else:
            try:
                _save_spot_compat(
                    name=(name or "").strip() or None,
                    structure=structure,
                    lat=float(lat),
                    lon=float(lon),
                    notes=(notes or "").strip() or None,
                    edge_facing=facing,
                )
                st.success("Structure spot saved.")
            except Exception as e:
                st.error(f"Could not save structure spot: {e}")

    # 2. Excel / CSV bulk import using the same structure fields
    st.divider()
    st.subheader("Import from Excel or CSV")
    uploaded = st.file_uploader("Upload .xlsx, .xls, or .csv", type=["xlsx", "xls", "csv"])
    if uploaded is None:
        return

    try:
        if uploaded.name.lower().endswith(".csv"):
            df = pd.read_csv(uploaded)
        else:
            df = pd.read_excel(uploaded)
    except Exception as e:
        st.error(f"Could not read file: {e}")
        return

    st.dataframe(df.head(25), width="stretch", hide_index=True)

    lat_col = _normalize_col(df, "lat", "latitude")
    lon_col = _normalize_col(df, "lon", "lng", "longitude")
    struct_col = _normalize_col(df, "structure", "structure_type", "type")
    name_col = _normalize_col(df, "name", "spot_name", "title")
    notes_col = _normalize_col(df, "notes", "note", "description")
    facing_col = _normalize_col(df, "edge_facing", "facing", "direction")

    if not lat_col or not lon_col:
        st.warning("Include Latitude/lat and Longitude/lon columns in your sheet.")
        return

    if st.button("Import all rows", key="import_excel_rows"):
        saved = 0
        skipped = 0
        for _, row in df.iterrows():
            r_lat = row.get(lat_col)
            r_lon = row.get(lon_col)
            if pd.isna(r_lat) or pd.isna(r_lon):
                skipped += 1
                continue
            try:
                la = float(r_lat)
                lo = float(r_lon)
            except (TypeError, ValueError):
                skipped += 1
                continue
            if not (-90.0 <= la <= 90.0 and -180.0 <= lo <= 180.0) or abs(la) >= 89.9 or abs(lo) >= 179.9:
                skipped += 1
                continue

            raw_struct = row.get(struct_col) if struct_col else None
            st_val = str(raw_struct).strip() if raw_struct is not None and not pd.isna(raw_struct) else ""
            if not st_val or st_val == "Choose a structure type":
                st_val = "Structure"

            raw_name = row.get(name_col) if name_col else None
            nm_val = str(raw_name).strip() if raw_name is not None and not pd.isna(raw_name) else ""

            raw_notes = row.get(notes_col) if notes_col else None
            nt_val = str(raw_notes).strip() if raw_notes is not None and not pd.isna(raw_notes) else ""

            raw_facing = row.get(facing_col) if facing_col else None
            fc_val = str(raw_facing).strip() if raw_facing is not None and not pd.isna(raw_facing) else "Unknown"
            if fc_val not in EDGE_FACINGS:
                fc_val = "Unknown"

            try:
                _save_spot_compat(
                    name=nm_val or None,
                    structure=st_val,
                    lat=la,
                    lon=lo,
                    notes=nt_val or None,
                    edge_facing=fc_val,
                )
                saved += 1
            except Exception:
                skipped += 1

        st.success(f"Imported {saved} structure spots (skipped {skipped}).")
