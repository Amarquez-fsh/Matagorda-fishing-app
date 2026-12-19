"""Import spots page.

* Single spot: the SAME form as 'Add a structure spot' on the catch-log page
  (catch_ui.structure_form): structure type, GPS option, lat/lon, name, notes, edge facing.
* Bulk: Excel (.xlsx/.xls) or CSV, mapped to those same fields, saved through the SAME
  catchlog writer (Neon Postgres table `marked_spots`) that catchlog.list_spots() reads."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from fishing import catchlog, structure, today
from fishing.catch_ui import FACES, db_status_banner, structure_form
from fishing.coords import valid_coords

_DIRS = set(FACES[1:])
_WORDS = {"north": "N", "northeast": "NE", "east": "E", "southeast": "SE",
          "south": "S", "southwest": "SW", "west": "W", "northwest": "NW"}


def _col(df: pd.DataFrame, *aliases: str):
    low = {str(c).strip().lower(): c for c in df.columns}
    return next((low[a] for a in aliases if a in low), None)


def _text(v) -> str:
    return "" if v is None or pd.isna(v) else str(v).strip()


def _structure(v) -> str:
    """Map free-form types ('Jetty', 'Wreck') onto the structure types the app scores."""
    t = _text(v)
    if not t or t.lower().startswith("choose"):
        return "Other"
    if t in structure.STRUCTURES:
        return t
    canon = today.scoring_type(t)
    return canon if canon in structure.STRUCTURES else t


def _face(v) -> str | None:
    t = _text(v)
    return t.upper() if t.upper() in _DIRS else _WORDS.get(t.lower())


def render_import_page() -> None:
    st.title("Add / import structure spots")
    if msg := st.session_state.pop("saved_msg", None):
        st.success(msg)
    if not db_status_banner():
        st.stop()

    # ---- 1. single spot: identical to "Add a structure spot" ----
    st.subheader("Add a structure spot")
    structure_form("imp", source="manual")

    # ---- 2. bulk import ----
    st.divider()
    st.subheader("Import from Excel or CSV")
    st.caption("Columns (any order, any capitalization): latitude / lat, longitude / lon / lng, "
               "structure / type, name, notes, edge_facing / facing. Free-form types such as "
               "'Jetty' are matched to the app's structure types.")
    up = st.file_uploader("Upload .xlsx, .xls, or .csv", type=["xlsx", "xls", "csv"],
                          key="import_file")
    if up is None:
        return
    try:
        if up.name.lower().endswith(".csv"):
            df = pd.read_csv(up)
        else:
            xl = pd.ExcelFile(up)
            sheet = (st.selectbox("Sheet", xl.sheet_names, key="import_sheet")
                     if len(xl.sheet_names) > 1 else xl.sheet_names[0])
            df = xl.parse(sheet)
    except ImportError as e:
        st.error(f"Missing file reader: {e}. Add openpyxl (.xlsx) and xlrd (.xls) to "
                 "requirements.txt.")
        return
    except Exception as e:
        st.error(f"Could not read file: {e}")
        return

    c_lat = _col(df, "lat", "latitude")
    c_lon = _col(df, "lon", "lng", "long", "longitude")
    if not c_lat or not c_lon:
        st.warning("Include Latitude and Longitude columns.")
        st.dataframe(df.head(10), hide_index=True)
        return
    c_type = _col(df, "structure", "structure_type", "type")
    c_name = _col(df, "name", "spot_name", "title")
    c_note = _col(df, "notes", "note", "description")
    c_face = _col(df, "edge_facing", "facing", "faces", "direction")

    rows: list[dict] = []
    bad: list[str] = []
    for i, (_, r) in enumerate(df.iterrows(), start=2):  # i = spreadsheet row number
        try:
            la, lo = float(r[c_lat]), float(r[c_lon])
        except (TypeError, ValueError):
            bad.append(f"row {i}: latitude/longitude is not a number")
            continue
        if not valid_coords(la, lo):
            bad.append(f"row {i}: coordinates out of range ({la}, {lo})")
            continue
        rows.append({
            "name": _text(r[c_name]) if c_name else "",
            "structure": _structure(r[c_type]) if c_type else "Other",
            "lat": la,
            "lon": lo,
            "faces": _face(r[c_face]) if c_face else None,
            "notes": _text(r[c_note]) if c_note else "",
        })

    st.markdown(f"**{len(rows)} valid rows**, {len(bad)} skipped.")
    if rows:
        st.dataframe(pd.DataFrame(rows).head(25), hide_index=True, width="stretch")
    if bad:
        with st.expander(f"Skipped rows ({len(bad)})"):
            st.write("\n".join(bad[:50]))

    if rows and st.button("Import all valid rows", type="primary", key="import_rows"):
        try:
            saved, dups = catchlog.add_spots(rows, source="import")
            total = len(catchlog.list_spots())  # read back from the same table the map uses
        except Exception as e:
            st.error(f"Import failed, nothing was saved: {e}")
            return
        st.success(
            f"Imported {saved} spots ({dups} already saved, {len(bad)} invalid). The "
            f"{catchlog.backend()} database now holds {total} spots. All of them show on the "
            "Conditions & forecast map regardless of the Search radius.")
