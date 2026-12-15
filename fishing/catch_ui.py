"""Catch log pieces for the main page: log a catch from a photo, browse/edit/back up history.
Learned spots are drawn on the main page map (see app.py and learn.py)."""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any

import streamlit as st
from streamlit_js_eval import get_geolocation

from fishing import catchlog, learn, photo
from fishing.constants import DEFAULT_LAT, DEFAULT_LON
from fishing.formatting import viewer_tz
from fishing.history_weather import snapshot
from fishing.species import SPECIES_DB

BAIT_TYPES = ["Live bait", "Cut / dead bait", "Soft plastic", "Hard bait (plug / crankbait)",
              "Spoon", "Jig", "Topwater", "Fly", "Other"]


def water_type_of(species: str) -> str | None:
    """'Saltwater' or 'Freshwater' for a known species, None for 'Other'.
    (Species categories are Inshore / Nearshore / Offshore / Freshwater, but the learning
    code and the saved catches only distinguish salt from fresh.)"""
    p = SPECIES_DB.get(species)
    if p is None:
        return None
    return "Freshwater" if p.category == "Freshwater" else "Saltwater"


def _num(x: Any, default: float = 0.0) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def _snap(lat: float, lon: float, when: datetime, wt: float | None, salt: bool) -> dict[str, Any]:
    """Conditions snapshot. Its HTTP requests are cached on success only (fishing.net), so a
    failed lookup is retried on the next run instead of being remembered and saved."""
    return snapshot(lat, lon, when, water_temp_f=wt, tide=salt)


def _build_draft(raw: bytes | None) -> dict[str, Any]:
    last = st.session_state.get("last_loc") or (
        st.session_state.get("lat", DEFAULT_LAT), st.session_state.get("lon", DEFAULT_LON))
    d: dict[str, Any] = {"lat": last[0], "lon": last[1], "loc_src": "last catch / current search location",
                         "when_utc": datetime.now(timezone.utc), "time_src": "now",
                         "ai": None, "jpeg": None, "error": None}
    if raw is None:
        return d
    try:
        d["jpeg"] = photo.prepare_image(raw)
    except Exception as e:
        d["error"] = f"Could not read that image ({type(e).__name__}). Try a JPEG or PNG."
        return d
    ex = photo.read_exif(raw)
    if ex["lat"] is not None:
        d["lat"], d["lon"], d["loc_src"] = ex["lat"], ex["lon"], "photo GPS"
    if ex["taken_utc"] is not None:
        d["when_utc"], d["time_src"] = ex["taken_utc"], ex["time_src"]
    elif ex["taken_naive_local"] is not None:
        tz, _ = viewer_tz()
        d["when_utc"] = ex["taken_naive_local"].replace(tzinfo=tz).astimezone(timezone.utc)
        d["time_src"] = ex["time_src"]
    d["ai"] = photo.identify_fish(d["jpeg"], list(SPECIES_DB))
    return d


def _forget_widgets(sid: str) -> None:
    """Drop this draft's widget state so the next catch starts from fresh defaults."""
    for k in [k for k in st.session_state if str(k).endswith(f"_{sid}")]:
        del st.session_state[k]


def _log_form() -> None:
    tz, tz_name = viewer_tz()
    n = st.session_state.get("up_n", 0)
    up = st.file_uploader("Photo of your catch", type=["jpg", "jpeg", "png", "webp", "heic"],
                          key=f"up_{n}")
    raw = up.getvalue() if up else None
    if raw is None and st.button("Log without a photo"):
        st.session_state["manual_log"] = True
    if raw is None and not st.session_state.get("manual_log"):
        st.info("Upload a photo and the location, time, weather, tide and species suggestion "
                "are filled in for you. You add the bait or lure.")
        return

    sid = hashlib.sha1(raw).hexdigest()[:10] if raw else "manual"
    drafts = st.session_state.setdefault("drafts", {})
    if sid not in drafts:
        with st.spinner("Reading photo and looking up conditions..."):
            drafts[sid] = _build_draft(raw)
    d = drafts[sid]
    if d["error"]:
        st.error(d["error"])
        return
    if d["jpeg"]:
        st.image(d["jpeg"], width=320)

    # ---- species ----
    ai = d["ai"] or {}
    names = list(SPECIES_DB) + ["Other"]
    targets = st.session_state.get("target_species") or [names[0]]
    default_sp = ai.get("species") if ai.get("species") in names else st.session_state.get(
        "last_species", targets[0])
    if default_sp not in names:
        default_sp = names[0]
    sp = st.selectbox("Species", names, index=names.index(default_sp), key=f"sp_{sid}")
    sp_other = st.text_input("Species name", value=str(ai.get("other_name") or ""),
                             key=f"spo_{sid}") if sp == "Other" else ""
    if "error" in ai:
        st.caption(f"Species suggestion unavailable ({ai['error']}). Pick it by hand.")
    elif ai:
        st.caption(f"Suggested from the photo: {ai.get('species')} "
                   f"(confidence {_num(ai.get('confidence')):.0%}). {ai.get('note') or ''} "
                   "Please confirm. The photo (without its location data) was sent to the "
                   "Anthropic API for this suggestion.")
    elif d["jpeg"]:
        st.caption("Set ANTHROPIC_API_KEY to get a species suggestion from the photo.")
    water_type = water_type_of(sp) or st.radio(
        "Water type", ["Saltwater", "Freshwater"], horizontal=True, key=f"wt_{sid}")

    # ---- when ----
    local = d["when_utc"].astimezone(tz)
    c1, c2 = st.columns(2)
    day = c1.date_input("Date caught", value=local.date(), key=f"d_{sid}")
    tm = c2.time_input("Time caught", value=local.time().replace(second=0, microsecond=0),
                       key=f"t_{sid}")
    when_utc = datetime.combine(day, tm).replace(tzinfo=tz).astimezone(timezone.utc)
    st.caption(f"Time source: {d['time_src']}. Shown in {tz_name}.")
    if when_utc > datetime.now(timezone.utc):
        st.warning("That time is in the future; using now.")
        when_utc = datetime.now(timezone.utc)

    # ---- where ----
    st.session_state.setdefault(f"lat_{sid}", float(d["lat"]))
    st.session_state.setdefault(f"lon_{sid}", float(d["lon"]))
    if st.checkbox("Use my current GPS location instead", key=f"gps_{sid}"):
        loc = get_geolocation(component_key=f"geo_{sid}")
        co = (loc or {}).get("coords") if isinstance(loc, dict) else None
        if co and "latitude" in co and "longitude" in co:
            fix = (round(float(co["latitude"]), 5), round(float(co["longitude"]), 5))
            if d.get("gps_fix") != fix:  # apply each new fix once, so manual edits stick
                d["gps_fix"] = fix
                st.session_state[f"lat_{sid}"], st.session_state[f"lon_{sid}"] = fix
                d["loc_src"] = "browser GPS"
        else:
            st.info("Waiting for browser location permission...")
    l1, l2 = st.columns(2)
    lat = l1.number_input("Latitude", -90.0, 90.0, step=0.0001, format="%.5f", key=f"lat_{sid}")
    lon = l2.number_input("Longitude", -180.0, 180.0, step=0.0001, format="%.5f", key=f"lon_{sid}")
    st.caption(f"Location source: {d['loc_src']}."
               + (" The photo had no GPS data, so check this is the spot where you caught it."
                  if d["loc_src"].startswith("last") else ""))

    # ---- what you fill in ----
    st.markdown("**Bait / lure (the part only you know)**")
    b1, b2, b3 = st.columns(3)
    bait_type = b1.selectbox("Type", BAIT_TYPES, key=f"bt_{sid}")
    bait_name = b2.text_input("Name / size", placeholder='e.g. 4" paddle tail, live shrimp',
                              key=f"bn_{sid}")
    color = b3.text_input("Color", placeholder="e.g. new penny, chartreuse", key=f"bc_{sid}")
    e1, e2 = st.columns(2)
    length = e1.number_input("Length (in), optional", 0.0, 200.0,
                             min(200.0, max(0.0, _num(ai.get("length_in")))), 0.5,
                             key=f"len_{sid}")
    use_wt = e2.checkbox("I measured the water temperature", key=f"uwt_{sid}")
    wt = st.number_input("Water temp (°F)", 30.0, 100.0, 70.0, 0.5, key=f"wtv_{sid}") if use_wt else None
    notes = st.text_input("Notes, optional", key=f"nt_{sid}")

    # ---- auto conditions preview ----
    snap = _snap(round(lat, 4), round(lon, 4), when_utc, wt, water_type == "Saltwater")
    weather_ok = not any(e.startswith(("weather", "astro")) for e in snap["errors"])
    with st.expander("Conditions that will be saved with this catch", expanded=True):
        st.write(learn.describe(snap["features"]))
        if snap["errors"]:
            st.caption("Unavailable: " + ", ".join(snap["errors"]) + ". These are left blank, "
                       "not guessed. Reload the page to retry.")
        st.caption("Sources: " + "; ".join(f"{k}: {v}" for k, v in snap["sources"].items()))
    if not weather_ok:
        st.warning("The weather lookup failed, so this catch cannot be saved yet. A catch "
                   "saved without conditions can't teach the spot finder anything. "
                   "Change a field or reload to retry.")

    if st.button("Save catch", type="primary", key=f"save_{sid}", disabled=not weather_ok):
        species_final = (sp_other.strip() or "Other") if sp == "Other" else sp
        cid = catchlog.add_catch(
            caught_at=when_utc, lat=lat, lon=lon, species=species_final, water_type=water_type,
            bait_type=bait_type, bait_name=bait_name.strip(), color=color.strip(),
            length_in=length or None, notes=notes.strip(), conditions=snap["features"],
            sources={**snap["sources"], "location": d["loc_src"], "time": d["time_src"],
                     "species": "AI suggestion, user confirmed" if ai and "error" not in ai else "user"},
            jpeg=d["jpeg"],
        )
        st.session_state.update(last_loc=(lat, lon), last_species=sp, up_n=n + 1)
        st.session_state.pop("manual_log", None)
        drafts.pop(sid, None)
        _forget_widgets(sid)
        st.session_state["saved_msg"] = f"Saved catch #{cid}."
        st.rerun()


def _history() -> None:
    catches = catchlog.list_catches()
    if True:  # (nested expanders are not allowed, so this is a plain section)
        st.markdown("**Backup and restore**")
        st.download_button("Download backup (CSV)", catchlog.export_csv(),
                           file_name="catches_backup.csv", mime="text/csv",
                           disabled=not catches, key="bk_dl")
        st.caption("Photos are not in the backup. Hosted apps often lose local files on "
                   "restart, so download one now and then.")
        up = st.file_uploader("Restore from a backup CSV", type=["csv"], key="bk_up")
        if up is not None:
            sig = (up.name, up.size)
            if st.session_state.get("bk_done") != sig:
                st.session_state["bk_done"] = sig
                try:
                    added, skipped = catchlog.import_csv(up.getvalue())
                    st.success(f"Added {added} catch(es); skipped {skipped} duplicate or invalid row(s).")
                    if added:
                        catches = catchlog.list_catches()
                except Exception as e:
                    st.error(f"Could not read that file ({type(e).__name__}).")
    if not catches:
        st.info("Nothing logged yet.")
        return
    tz, _ = viewer_tz()
    st.dataframe(
        [{"ID": c["id"], "When": f"{c['caught_dt'].astimezone(tz):%Y-%m-%d %H:%M}",
          "Species": c["species"], "Length (in)": c["length_in"], "Bait": c["bait_name"] or c["bait_type"],
          "Color": c["color"], "Lat": round(c["lat"], 4), "Lon": round(c["lon"], 4),
          "Conditions": learn.describe(c["conditions"])} for c in catches],
        hide_index=True, width="stretch",
    )

    by_id = {c["id"]: c for c in catches}
    sel = st.selectbox("Edit or delete a catch", [None] + list(by_id),
                       format_func=lambda x: "choose..." if x is None else
                       f"#{x}  {by_id[x]['caught_dt'].astimezone(tz):%Y-%m-%d}  {by_id[x]['species']}",
                       key="hist_sel")
    if sel is None:
        return
    c = by_id[sel]
    left, right = st.columns([1, 2])
    with left:
        if c["photo_path"]:
            try:
                st.image(c["photo_path"], width=240)
            except Exception:
                st.caption("Photo file not found.")
        if st.button("Delete this catch", key=f"del_{sel}"):
            catchlog.delete_catch(int(sel))
            st.session_state.pop("hist_sel", None)
            st.rerun()
    with right, st.form(f"edit_{sel}"):
        st.caption("Location, time and conditions stay as captured. Fix the parts you typed.")
        names = list(SPECIES_DB) + ["Other"]
        cur_sp = c["species"] if c["species"] in names else "Other"
        e_sp = st.selectbox("Species", names, index=names.index(cur_sp))
        e_other = st.text_input("Species name (if Other)",
                                value="" if c["species"] in names else c["species"])
        cur_bt = c["bait_type"] or "Other"
        types = BAIT_TYPES if cur_bt in BAIT_TYPES else [cur_bt] + BAIT_TYPES
        e_bt = st.selectbox("Bait type", types, index=types.index(cur_bt))
        e_bn = st.text_input("Bait name / size", value=c["bait_name"] or "")
        e_col = st.text_input("Color", value=c["color"] or "")
        e_len = st.number_input("Length (in), 0 = unknown", 0.0, 200.0, _num(c["length_in"]), 0.5)
        e_notes = st.text_input("Notes", value=c["notes"] or "")
        if st.form_submit_button("Save changes", type="primary"):
            sp_final = (e_other.strip() or "Other") if e_sp == "Other" else e_sp
            catchlog.update_catch(
                int(sel), species=sp_final,
                water_type=water_type_of(sp_final) or c["water_type"],
                bait_type=e_bt, bait_name=e_bn.strip(), color=e_col.strip(),
                length_in=e_len or None, notes=e_notes.strip())
            st.rerun()


def render_log_section() -> None:
    """Catch logging on the main page: one expander, photo fills in the rest."""
    if msg := st.session_state.pop("saved_msg", None):
        st.success(msg)
    with st.expander("Log a catch from a photo (location, time, weather and tide fill in "
                     "automatically)", expanded=False):
        _log_form()


def render_history_section() -> None:
    """Catch history: view, edit, delete, back up. Shown even when empty so a backup can
    be restored."""
    n = len(catchlog.list_catches())
    with st.expander(f"Logged catch history ({n} catches): view, edit, delete, backup",
                     expanded=False):
        _history()
