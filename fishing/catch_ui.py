"""Streamlit page: log a catch from a photo, mark structure on a satellite map, see today's
best spots, browse history."""
from __future__ import annotations

import csv
import hashlib
import html
import io
import traceback
from datetime import datetime, timezone
from typing import Any

import folium
import streamlit as st
from streamlit_folium import st_folium
from streamlit_js_eval import get_geolocation

from fishing import basemaps, catchlog, learn, photo, structure
from fishing.constants import DEFAULT_LAT, DEFAULT_LON
from fishing.coords import as_point
from fishing.formatting import viewer_tz
from fishing.history_weather import snapshot
from fishing.species import SPECIES_DB

BAIT_TYPES = ["Live bait", "Cut / dead bait", "Soft plastic", "Hard bait (plug / crankbait)",
              "Spoon", "Jig", "Topwater", "Fly", "Other"]
FACES = ["Unknown", "N", "NE", "E", "SE", "S", "SW", "W", "NW"]


@st.cache_data(ttl=900, show_spinner=False)
def _snap(lat: float, lon: float, when_iso: str, wt: float | None, tide: bool) -> dict[str, Any]:
    return snapshot(lat, lon, datetime.fromisoformat(when_iso), water_temp_f=wt, tide=tide)


def _home(spots: list[dict], catches: list[dict]) -> tuple[float, float]:
    """Where to center: the most recently added valid spot or catch."""
    pts = []
    for row in list(spots) + list(catches):
        p = as_point(row)
        if p:
            pts.append((str(row.get("created_at") or ""), p[0], p[1]))
    if not pts:
        return (DEFAULT_LAT, DEFAULT_LON)
    _, la, lo = max(pts)
    return (la, lo)


# ===================================================================== map
def _make_map(center: tuple[float, float], zoom: int, *, spots: list[dict],
              catches: list[dict], scores: dict[int, int] | None = None,
              pending: tuple[float, float] | None = None, fit: bool = False) -> folium.Map:
    spots = [s for s in spots if as_point(s)]
    catches = [c for c in catches if as_point(c)]
    fmap = folium.Map(location=list(center), zoom_start=zoom, tiles=None, max_zoom=21)
    basemaps.add_basemaps(fmap)

    fg = folium.FeatureGroup(name="My marked spots", show=True)
    for s in spots:
        sc = None if scores is None else scores.get(s["id"])
        if sc is None:
            fill = structure.STRUCTURES.get(s["structure"], {}).get("color", "#888")
        else:
            fill = "#2e9e4f" if sc >= 65 else "#f0a030" if sc >= 45 else "#888888"
        label = html.escape(s.get("name") or s["structure"])
        body = f"<b>{label}</b><br>{html.escape(s['structure'])}"
        if sc is not None:
            body += f"<br>Today's score: {sc}"
        if s.get("notes"):
            body += f"<br>{html.escape(s['notes'])}"
        folium.CircleMarker(
            [s["lat"], s["lon"]], radius=9, color="white", weight=2, fill=True,
            fill_color=fill, fill_opacity=0.9, tooltip=label,
            popup=folium.Popup(body, max_width=260),
        ).add_to(fg)
    fg.add_to(fmap)

    fc = folium.FeatureGroup(name="My catches", show=True)
    for c in catches:
        folium.CircleMarker(
            [c["lat"], c["lon"]], radius=5, color="white", weight=1, fill=True,
            fill_color="#1e66f5", fill_opacity=0.95,
            tooltip=f"{c['species']} · {c['caught_dt']:%b %d, %Y}",
        ).add_to(fc)
    fc.add_to(fmap)

    if pending:
        folium.Marker(list(pending), tooltip="New spot (not saved yet)",
                      icon=folium.Icon(color="red", icon="plus", prefix="fa")).add_to(fmap)
    if fit:
        pts = [[s["lat"], s["lon"]] for s in spots] + [[c["lat"], c["lon"]] for c in catches]
        if len(pts) > 1:
            fmap.fit_bounds(pts, padding=(30, 30))
    basemaps.finish(fmap)
    return fmap


def _cached_map(slot: str, center: tuple[float, float], zoom: int, **kw: Any) -> folium.Map:
    """Reuse the same Folium object while its content is unchanged, so Leaflet keeps the
    zoom and pan the person left it at across reruns."""
    sig = hashlib.sha1(repr((
        center, zoom,
        [(s["id"], s["lat"], s["lon"], s["structure"]) for s in kw["spots"]],
        [c["id"] for c in kw["catches"]],
        sorted((kw.get("scores") or {}).items()),
        kw.get("fit"),
    )).encode()).hexdigest()
    hit = st.session_state.get(slot)
    if hit and hit[0] == sig:
        return hit[1]
    fmap = _make_map(center, zoom, **kw)
    st.session_state[slot] = (sig, fmap)
    return fmap


def _legend() -> None:
    with st.expander("Color key"):
        st.markdown(
            " &nbsp; ".join(f"<span style='color:{p['color']}'>●</span> {n}"
                            for n, p in structure.STRUCTURES.items())
            + " &nbsp; <span style='color:#1e66f5'>●</span> catch",
            unsafe_allow_html=True)


def _spots_tab() -> None:
    spots, catches = catchlog.list_spots(), catchlog.list_catches()
    view = st.session_state.setdefault("map_view", {"center": _home(spots, catches), "zoom": 11})
    pn = st.session_state.get("pin_n", 0)
    pending = st.session_state.get("pending_pin")

    st.caption("Zoom in on the satellite view, then click the exact spot to drop a pin. Fill "
               "in the form under the map and save. Saved spots stay put when you switch layers.")
    fmap = _cached_map("_spot_map", tuple(view["center"]), view["zoom"],
                       spots=spots, catches=catches)
    pin_fg = None
    if pending:  # drawn through the component so the base map is NOT rebuilt on each click
        pin_fg = folium.FeatureGroup(name="New spot")
        folium.Marker(list(pending), tooltip="New spot (not saved yet)",
                      icon=folium.Icon(color="red", icon="plus", prefix="fa")).add_to(pin_fg)
    # Only clicks are returned: panning and zooming never trigger a rerun.
    out = st_folium(fmap, height=580, use_container_width=True, key="spot_map",
                    returned_objects=["last_clicked"], feature_group_to_add=pin_fg)
    _legend()
    _lc = (out or {}).get("last_clicked") if out else None
    st.caption("Last map click: " + (f"{_lc['lat']:.5f}, {_lc['lng']:.5f}" if _lc
                                      else "none received yet. Tap the map once."))
    if out:
        lc = out.get("last_clicked")
        if lc and (lc["lat"], lc["lng"]) != st.session_state.get("_click_seen"):
            st.session_state["_click_seen"] = (lc["lat"], lc["lng"])
            st.session_state["pending_pin"] = (lc["lat"], lc["lng"])
            st.rerun()

    if pending:
        lat, lon = pending
        st.markdown(f"**New spot at {lat:.5f}, {lon:.5f}**")
        c1, c2 = st.columns(2)
        stype = c1.selectbox("Structure type", structure.STRUCTURE_NAMES + ["Other"],
                             key=f"ns_type_{pn}")
        name = c2.text_input("Name (optional)", placeholder="e.g. Chester Island south point",
                             key=f"ns_name_{pn}")
        c3, c4 = st.columns(2)
        faces = c3.selectbox("Which way does this edge or shoreline face? (optional)", FACES,
                             key=f"ns_faces_{pn}",
                             help="Lets the app know if wind blows onto it or it is sheltered.")
        notes = c4.text_input("Notes (optional)", key=f"ns_notes_{pn}")
        b1, b2, _ = st.columns([1, 1, 4])
        if b1.button("Save spot", type="primary", key=f"ns_save_{pn}"):
            catchlog.add_spot(name=name.strip(), structure=stype, lat=lat, lon=lon,
                              faces=None if faces == "Unknown" else faces,
                              notes=notes.strip(), source="manual")
            st.session_state.update(pending_pin=None, pin_n=pn + 1,
                                    saved_msg="Spot saved.")
            st.rerun()
        if b2.button("Cancel", key=f"ns_cancel_{pn}"):
            st.session_state.update(pending_pin=None, pin_n=pn + 1)
            st.rerun()

    if spots:
        with st.expander(f"Manage marked spots ({len(spots)})"):
            st.dataframe(
                [{"ID": s["id"], "Name": s["name"], "Structure": s["structure"],
                  "Faces": s.get("faces") or "", "Lat": round(s["lat"], 5),
                  "Lon": round(s["lon"], 5), "Notes": s.get("notes") or "",
                  "Source": s.get("source") or ""} for s in spots],
                hide_index=True, width="stretch")
            did = st.selectbox("Delete a spot", [None] + [s["id"] for s in spots],
                               format_func=lambda x: "choose..." if x is None else f"#{x}",
                               key="del_spot")
            if did is not None and st.button("Delete spot"):
                catchlog.delete_spot(int(did))
                st.rerun()


def _db_problem(e: Exception) -> None:
    msg = str(e).splitlines()[0] if str(e) else type(e).__name__
    if len(msg) > 300:
        msg = msg[:300] + "..."
    st.error(
        "Cannot connect to the database, so saved spots and catches cannot be loaded or saved. "
        "Check DATABASE_URL in your Streamlit secrets (a 'password authentication failed' "
        "message means the password in the URL is wrong; copy a fresh connection string from "
        f"Neon, then use the self-test below).\n\nDetails: {msg}"
    )


def render_saved_map(lat: float, lon: float, zoom: int = 11, key: str = "saved_map") -> None:
    """Satellite map showing ONLY the person's own marked spots and logged catches."""
    try:
        spots, catches = catchlog.list_spots(), catchlog.list_catches()
    except Exception as e:
        _db_problem(e)
        return
    fmap = _cached_map(f"_map_{key}", (lat, lon), zoom, spots=spots, catches=catches)
    st_folium(fmap, height=560, use_container_width=True, key=key, returned_objects=[])
    if not spots and not catches:
        st.caption("No spots or catches saved yet. Mark spots on the 'Map & spots' tab of the "
                   "catch log page.")
    else:
        st.caption(f"Your {len(spots)} marked spots and {len(catches)} logged catches.")


def _safe(fn) -> None:
    """Run a tab; show the real error (Streamlit hides uncaught ones on hosted apps)."""
    try:
        fn()
    except Exception as e:  # st.rerun() is not an Exception subclass, so it passes through
        st.error(f"{type(e).__name__}: {e}")
        with st.expander("Technical details (send this if you ask for help)"):
            st.code(traceback.format_exc())


# ===================================================================== log a catch
def _build_draft(raw: bytes | None) -> dict[str, Any]:
    last = st.session_state.get("last_loc", (DEFAULT_LAT, DEFAULT_LON))
    d: dict[str, Any] = {"lat": last[0], "lon": last[1], "loc_src": "last used / default location",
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


def _log_tab() -> None:
    tz, tz_name = viewer_tz()
    n = st.session_state.get("up_n", 0)
    up = st.file_uploader("Photo of your catch", type=["jpg", "jpeg", "png", "webp", "heic"],
                          key=f"up_{n}")
    raw = up.getvalue() if up else None
    if raw:
        st.caption(f"Photo received ({len(raw) / 1024:.0f} KB).")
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

    ai = d["ai"] or {}
    names = list(SPECIES_DB) + ["Other"]
    default_sp = ai.get("species") if ai.get("species") in names else st.session_state.get(
        "last_species", names[0])
    if default_sp not in names:
        default_sp = names[0]
    sp = st.selectbox("Species", names, index=names.index(default_sp), key=f"sp_{sid}")
    sp_other = st.text_input("Species name", value=ai.get("other_name") or "",
                             key=f"spo_{sid}") if sp == "Other" else ""
    if "error" in ai:
        st.caption(f"Species suggestion unavailable ({ai['error']}). Pick it by hand.")
    elif ai:
        st.caption(f"Suggested from the photo: {ai.get('species')} "
                   f"(confidence {float(ai.get('confidence') or 0):.0%}). {ai.get('note') or ''} "
                   "Please confirm.")
    elif d["jpeg"]:
        st.caption("Set ANTHROPIC_API_KEY to get a species suggestion from the photo.")
    water_type = SPECIES_DB[sp].category if sp in SPECIES_DB else st.radio(
        "Water type", ["Saltwater", "Freshwater"], horizontal=True, key=f"wt_{sid}")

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

    if st.checkbox("Use my current GPS location instead", key=f"gps_{sid}"):
        loc = get_geolocation()
        co = (loc or {}).get("coords") if isinstance(loc, dict) else None
        if co and "latitude" in co:
            st.session_state[f"lat_{sid}"], st.session_state[f"lon_{sid}"] = (
                float(co["latitude"]), float(co["longitude"]))
            d["loc_src"] = "browser GPS"
        else:
            st.info("Waiting for browser location permission...")
    l1, l2 = st.columns(2)
    lat = l1.number_input("Latitude", -90.0, 90.0, float(d["lat"]), 0.0001, format="%.5f",
                          key=f"lat_{sid}")
    lon = l2.number_input("Longitude", -180.0, 180.0, float(d["lon"]), 0.0001, format="%.5f",
                          key=f"lon_{sid}")
    st.caption(f"Location source: {d['loc_src']}."
               + (" The photo had no GPS data, so check this is the spot where you caught it."
                  if d["loc_src"].startswith("last") else ""))

    st.markdown("**Bait / lure (the part only you know)**")
    b1, b2, b3 = st.columns(3)
    bait_type = b1.selectbox("Type", BAIT_TYPES, key=f"bt_{sid}")
    bait_name = b2.text_input("Name / size", placeholder='e.g. 4" paddle tail, live shrimp',
                              key=f"bn_{sid}")
    color = b3.text_input("Color", placeholder="e.g. new penny, chartreuse", key=f"bc_{sid}")
    e1, e2 = st.columns(2)
    length = e1.number_input("Length (in), optional", 0.0, 200.0,
                             float(ai.get("length_in") or 0.0), 0.5, key=f"len_{sid}")
    use_wt = e2.checkbox("I measured the water temperature", key=f"uwt_{sid}")
    wt = st.number_input("Water temp (°F)", 30.0, 100.0, 70.0, 0.5,
                         key=f"wtv_{sid}") if use_wt else None
    notes = st.text_input("Notes, optional", key=f"nt_{sid}")
    st_opts = ["None / not sure"] + structure.STRUCTURE_NAMES + ["Other"]
    struct = st.selectbox(
        "Structure at this spot (optional)", st_opts, key=f"stc_{sid}",
        help="If you pick one, this location is also saved as a marked structure spot.")

    is_salt = water_type == "Saltwater"
    snap = _snap(round(lat, 4), round(lon, 4), when_utc.isoformat(), wt, is_salt)
    with st.expander("Conditions that will be saved with this catch", expanded=True):
        st.write(learn.describe(snap["features"]))
        if snap["errors"]:
            st.caption("Unavailable: " + ", ".join(snap["errors"])
                       + ". These are left blank, not guessed.")
        st.caption("Sources: " + "; ".join(f"{k}: {v}" for k, v in snap["sources"].items()))

    if st.button("Save catch", type="primary", key=f"save_{sid}"):
        species_final = (sp_other.strip() or "Other") if sp == "Other" else sp
        cid = catchlog.add_catch(
            caught_at=when_utc, lat=lat, lon=lon, species=species_final, water_type=water_type,
            bait_type=bait_type, bait_name=bait_name.strip(), color=color.strip(),
            length_in=length or None, notes=notes.strip(), conditions=snap["features"],
            sources={**snap["sources"], "location": d["loc_src"], "time": d["time_src"],
                     "species": "AI suggestion, user confirmed" if ai and "error" not in ai
                     else "user"},
            jpeg=d["jpeg"],
        )
        extra = ""
        if struct != st_opts[0]:
            try:
                have = any(x["structure"] == struct
                           and learn._hav_nm(lat, lon, x["lat"], x["lon"]) <= 0.05
                           for x in catchlog.list_spots())
                if not have:
                    catchlog.add_spot(name=f"{species_final} spot", structure=struct, lat=lat,
                                      lon=lon, faces=None, notes="Added when logging a catch",
                                      source="catch")
                    extra = f" Also marked a {struct.lower()} spot there."
            except Exception as e:
                extra = f" (The catch saved, but the structure spot did not: {e})"
        st.session_state.update(last_loc=(lat, lon), last_species=sp, up_n=n + 1)
        st.session_state.pop("manual_log", None)
        drafts.pop(sid, None)
        st.session_state["saved_msg"] = f"Saved catch #{cid}." + extra
        st.rerun()


# ===================================================================== today's best
def _rec_tab() -> None:
    catches, spots = catchlog.list_catches(), catchlog.list_spots()
    if not catches and not spots:
        st.info("Mark some spots on the map and log a few catches; recommendations appear here.")
        return
    clat, clon = _home(spots, catches)

    c1, c2, c3 = st.columns(3)
    sp_opts = ["Any"] + sorted({c["species"] for c in catches})
    sp = c1.selectbox("Target species (for catch history)", sp_opts, key="rec_sp")
    clarity = c2.selectbox("Water clarity today", ["Clear", "Stained / Choppy"], key="rec_clarity")
    radius = c3.slider("Only within (NM)", 5, 300, 50, key="rec_rad")

    pool = [c for c in catches if sp == "Any" or c["species"] == sp]
    salt = any(c["water_type"] == "Saltwater" for c in catches) or bool(spots)
    hour = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    with st.spinner("Checking current conditions..."):
        snap = _snap(round(clat, 2), round(clon, 2), hour.isoformat(), None, salt)
    cur = snap["features"]
    st.markdown(f"**Conditions now** (near {clat:.2f}, {clon:.2f}): {learn.describe(cur)}")
    if snap["errors"]:
        st.caption("Unavailable right now: " + ", ".join(snap["errors"]))

    # ---- 1. marked spots ----
    near_spots = [s for s in spots
                  if as_point(s) and learn._hav_nm(clat, clon, s["lat"], s["lon"]) <= radius]
    st.subheader("Your marked spots, ranked for today")
    if not near_spots:
        st.info("No marked spots in this area yet. Add some on the 'Map & spots' tab.")
    else:
        ranked = structure.rank_spots(near_spots, pool, cur, clarity)
        scores = {r["spot"]["id"]: r["score"] for r in ranked}
        fmap = _cached_map("_rec_map", (clat, clon), 11, spots=near_spots, catches=pool,
                           scores=scores, fit=True)
        st_folium(fmap, height=480, use_container_width=True, key="rec_map", returned_objects=[])
        st.caption("Green 65+, orange 45+, gray below. Blue dots are your catches. The score "
                   "blends fishing rules of thumb for each structure type with how your own "
                   "catches near that spot match today's conditions.")
        for i, r in enumerate(ranked[:8], start=1):
            s = r["spot"]
            title = s["name"] or s["structure"]
            with st.expander(f"#{i}  {title}  ·  {r['score']}  ·  {s['structure']}",
                             expanded=(i <= 2)):
                if r["pros"]:
                    st.markdown("**Working for it today:** " + "; ".join(r["pros"]))
                if r["cons"]:
                    st.markdown("**Working against it:** " + "; ".join(r["cons"]))
                if r["n_near"]:
                    st.markdown(
                        f"**Your history here:** {r['n_near']} catches within about 0.25 NM, "
                        f"{r['n_similar']} in conditions like today's "
                        f"(history score {r['learned_score']}, rules score {r['rule_score']}).")
                    if r["baits"]:
                        st.markdown("**Worked in similar conditions:** " + "; ".join(r["baits"]))
                else:
                    st.caption("No catches logged here yet, so this is the rules score only.")
                st.caption(f"{s['lat']:.5f}, {s['lon']:.5f}")

    # ---- 2. general structure for today ----
    st.subheader("What to look for today")
    for r in structure.rank_types(cur, clarity)[:5]:
        with st.expander(f"{r['name']}  ·  {r['score']}", expanded=False):
            st.write(r["look"])
            if r["pros"]:
                st.markdown("**Why today:** " + "; ".join(r["pros"]))
            if r["cons"]:
                st.markdown("**Watch out:** " + "; ".join(r["cons"]))
    st.caption("These are rule-of-thumb scores from tide stage, spring/neap flow, wind, water "
               "temp and light. They have not been verified against your water, and the app "
               "has no depth, shoreline or current-speed data. Your own catch history is what "
               "makes the spot ranking smarter over time.")

    # ---- 3. catch hotspots ----
    if pool:
        st.subheader("Where you have actually caught fish")
        recs = learn.recommend(catches, cur, species=None if sp == "Any" else sp,
                               center=(clat, clon), max_dist_nm=float(radius))
        for i, r in enumerate(recs[:5], start=1):
            bc = r["best_catch"]
            with st.expander(f"#{i}  score {r['score']}  ·  {r['n_catches']} catches, "
                             f"{r['n_similar']} in similar conditions  ·  confidence "
                             f"{r['confidence']}", expanded=False):
                st.write(f"{r['lat']:.4f}, {r['lon']:.4f}. Species: "
                         + ", ".join(f"{k} ×{v}" for k, v in r["species"].items()))
                if r["why"]:
                    st.markdown(f"**Closest past catch** ({bc['caught_dt']:%b %d, %Y}, match "
                                f"{r['best_similarity']:.0%}):")
                    for line in r["why"]:
                        st.markdown(f"- {line}")
                if r["top_baits"]:
                    st.markdown("**What worked:** " + "; ".join(b for b, _ in r["top_baits"]))


# ===================================================================== add structure
def structure_form(prefix: str = "as", *, source: str = "manual") -> None:
    """The 'Add a structure spot' form. The Import page reuses this exact form so the two
    single-spot workflows can never drift apart. `prefix` keeps widget keys unique."""
    pn = st.session_state.get("pin_n", 0)
    pending = st.session_state.get("pending_pin")
    view = st.session_state.get("map_view")
    base = pending or (view["center"] if view else
                       st.session_state.get("last_loc", (DEFAULT_LAT, DEFAULT_LON)))
    tag = f"{pn}_{pending[0]:.5f}_{pending[1]:.5f}" if pending else str(pn)

    st.caption("Choose the structure, then set where it is: use your phone's GPS while you are "
               "on it, type coordinates, or drop a pin on the Map tab first.")
    if pending:
        st.info(f"Using the pin you dropped on the map ({pending[0]:.5f}, {pending[1]:.5f}).")
    stype = st.selectbox("Structure type", structure.STRUCTURE_NAMES + ["Other"], index=None,
                         placeholder="Choose a structure type", key=f"{prefix}_type_{tag}")
    if st.checkbox("Use my current GPS location", key=f"{prefix}_gps_{tag}"):
        loc = get_geolocation()
        co = (loc or {}).get("coords") if isinstance(loc, dict) else None
        if co and "latitude" in co:
            st.session_state[f"{prefix}_lat_{tag}"] = float(co["latitude"])
            st.session_state[f"{prefix}_lon_{tag}"] = float(co["longitude"])
        else:
            st.info("Waiting for browser location permission...")
    g1, g2 = st.columns(2)
    lat = g1.number_input("Latitude", -90.0, 90.0, float(base[0]), 0.0001, format="%.5f",
                          key=f"{prefix}_lat_{tag}")
    lon = g2.number_input("Longitude", -180.0, 180.0, float(base[1]), 0.0001, format="%.5f",
                          key=f"{prefix}_lon_{tag}")
    g3, g4 = st.columns(2)
    name = g3.text_input("Name (optional)", placeholder="e.g. Chester Island south point",
                         key=f"{prefix}_name_{tag}")
    notes = g4.text_input("Notes (optional)", key=f"{prefix}_notes_{tag}")
    faces = st.selectbox("Which way does this edge face? (optional)", FACES,
                         key=f"{prefix}_faces_{tag}",
                         help="Lets the app tell if wind blows onto it or it is sheltered.")
    if st.button("SAVE STRUCTURE", type="primary", use_container_width=True,
                 disabled=stype is None, key=f"{prefix}_save_{tag}"):
        try:
            catchlog.add_spot(name=name.strip(), structure=stype, lat=lat, lon=lon,
                              faces=None if faces == "Unknown" else faces,
                              notes=notes.strip(), source=source)
        except ValueError as e:
            st.error(str(e))
            return
        st.session_state.update(pending_pin=None, pin_n=pn + 1,
                                saved_msg=f"Saved {stype.lower()} at {lat:.5f}, {lon:.5f}.")
        st.rerun()


def _structure_form() -> None:
    structure_form("as")


# ===================================================================== history
def _hist_tab() -> None:
    catches = catchlog.list_catches()
    if not catches:
        st.info("Nothing logged yet.")
        return
    tz, _ = viewer_tz()
    rows = [{"ID": c["id"], "When": f"{c['caught_dt'].astimezone(tz):%Y-%m-%d %H:%M}",
             "Species": c["species"], "Length (in)": c["length_in"],
             "Bait": c["bait_name"] or c["bait_type"], "Color": c["color"],
             "Lat": round(c["lat"], 5), "Lon": round(c["lon"], 5),
             "Conditions": learn.describe(c["conditions"])} for c in catches]
    st.dataframe(rows, hide_index=True, width="stretch")

    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
    st.download_button("Download catches as CSV (backup)", buf.getvalue(), "catches.csv",
                       "text/csv")

    pick = st.selectbox("View photo / delete a catch", [None] + [c["id"] for c in catches],
                        format_func=lambda x: "choose..." if x is None else f"#{x}",
                        key="hist_pick")
    if pick is not None:
        img = catchlog.get_photo(int(pick))
        if img:
            st.image(img, width=360)
        else:
            st.caption("No photo saved for this catch.")
        if st.button("Delete this catch"):
            catchlog.delete_catch(int(pick))
            st.rerun()


def render_action_buttons() -> None:
    """The two big buttons. Shown at the top of BOTH pages."""
    if msg := st.session_state.pop("saved_msg", None):
        st.success(msg)
    b1, b2 = st.columns(2)
    if b1.button("📷  UPLOAD PHOTO", type="primary", use_container_width=True, key="btn_photo"):
        st.session_state["action"] = "photo"
    if b2.button("📍  ADD STRUCTURE", type="primary", use_container_width=True, key="btn_struct"):
        st.session_state["action"] = "structure"
    action = st.session_state.get("action")
    if action:
        with st.container(border=True):
            if st.button("Close", key="btn_close"):
                st.session_state["action"] = None
                st.rerun()
            if action == "photo":
                st.subheader("Upload a photo of your catch")
                _safe(_log_tab)  # photo reading and autofill do not need the database
            else:
                st.subheader("Add a structure spot")
                _safe(_structure_form)


def db_status_banner() -> bool:
    """Real connection check + self-test button + loud warnings. Returns True if usable.
    Shared by the Catch log and Import pages."""
    db_ok, backend = True, "unknown"
    try:
        backend = catchlog.backend()
        catchlog.list_spots()  # forces a real connection so a bad password shows up here
    except Exception as e:
        db_ok = False
        _db_problem(e)
    with st.expander("Connection check", expanded=not db_ok):
        if st.button("Run database self-test", key="db_selftest"):
            for label, ok, detail in catchlog.diagnose():
                (st.success if ok else st.error)(f"{label}: {detail}")
    fb = catchlog.fallback_reason() if db_ok else None
    if fb:
        st.error("Could not reach your Neon database, so the app is saving to TEMPORARY local "
                 "storage. Everything saved now is erased when the app restarts. Download a "
                 "CSV backup from the history tab if you want to keep it. Fix DATABASE_URL in "
                 f"your secrets (the app retries every 30 seconds).\n\nReason: {fb}")
    elif db_ok and backend == "sqlite":
        st.warning("Saving to a local file. On a cloud host this is erased whenever the app "
                   "restarts. Set DATABASE_URL to a hosted Postgres database to keep your "
                   "catches, photos and spots permanently.")
    return db_ok


def render_catch_page() -> None:
    st.title("Catch Log & Learned Spots")
    db_ok = db_status_banner()
    render_action_buttons()

    t_map, t_rec, t_hist = st.tabs(["Map", "Today's best", "Catch history"])
    for tab, fn in ((t_map, _spots_tab), (t_rec, _rec_tab), (t_hist, _hist_tab)):
        with tab:
            if db_ok:
                _safe(fn)
            else:
                st.info("This tab needs the database connection. See the error at the top.")
