from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import streamlit as st
from streamlit_folium import st_folium

from fishing import catchlog, learn, structure
from fishing.constants import DEFAULT_LAT, DEFAULT_LON
from fishing.formatting import viewer_tz
from fishing.history_weather import snapshot
from fishing.catch_ui import (
    _log_tab as _log_catch_tab,
    _structure_form as _add_structure_form,
    _home as _home_center,
    _db_problem,
    _safe,
    _make_map as _make_map_full,
)

from reef_ui import apply_global_styles, header, section_title, condition_cards


# -------------------------------------------------------------------
# PAGE CONFIG
# -------------------------------------------------------------------

st.set_page_config(
    page_title="Reef IQ - Private Fishing",
    page_icon="🎣",
    layout="wide",
    initial_sidebar_state="collapsed",
)


# -------------------------------------------------------------------
# HELPERS
# -------------------------------------------------------------------

@st.cache_data(ttl=900, show_spinner=False)
def _snap(lat: float, lon: float, when_iso: str, wt: float | None, tide: bool) -> dict[str, Any]:
    """Cached wrapper around history_weather.snapshot, same pattern as your catch_ui."""
    return snapshot(lat, lon, datetime.fromisoformat(when_iso), water_temp_f=wt, tide=tide)


def action_panel() -> None:
    """Inline quick actions: log catch / add structure, using your existing forms."""
    if msg := st.session_state.pop("saved_msg", None):
        st.success(msg)

    c1, c2, _ = st.columns([1.3, 1.3, 3])

    with c1:
        if st.button("📷  Log catch", type="primary", use_container_width=True, key="reef_btn_photo"):
            st.session_state["reef_action"] = "photo"

    with c2:
        if st.button("📍  Add structure", type="secondary", use_container_width=True, key="reef_btn_struct"):
            st.session_state["reef_action"] = "structure"

    action = st.session_state.get("reef_action")
    if not action:
        return

    st.divider()
    top_row = st.columns([1, 5])
    if top_row[0].button("Close", key="reef_btn_close"):
        st.session_state["reef_action"] = None
        st.rerun()

    if action == "photo":
        st.subheader("Log a catch")
        _safe(_log_catch_tab)  # uses your existing catch logging UI + logic
    else:
        st.subheader("Add a structure spot")
        _safe(_add_structure_form)  # uses your existing structure-add UI + logic

    st.divider()


def conditions_section(center_lat: float, center_lon: float) -> dict[str, Any]:
    """Show 'conditions now' using UI cards; return feature snapshot for recommendations."""
    tz, tz_name = viewer_tz()
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)

    tries_catches, tries_spots = catchlog.list_catches(), catchlog.list_spots()
    salt = any(c["water_type"] == "Saltwater" for c in tries_catches) or bool(tries_spots)

    with st.spinner("Loading current conditions..."):
        snap = _snap(round(center_lat, 2), round(center_lon, 2), now.isoformat(), None, salt)

    cur = snap["features"]

    section_title("Conditions now")
    st.caption(f"Near {center_lat:.2f}, {center_lon:.2f} · times in {tz_name}")

    from fishing.geo import cardinal

    wind_speed = cur.get("wind_speed_mph")
    wind_dir = cur.get("wind_dir_deg")
    if wind_speed is None:
        wind_main = "n/a"
        wind_sub = "Wind speed unavailable"
    else:
        if wind_dir is not None:
            wind_main = f"{wind_speed:.0f} mph {cardinal(wind_dir)}"
        else:
            wind_main = f"{wind_speed:.0f} mph"
        wind_sub = "Model wind at surface"

    tide_state = cur.get("tide_state")
    tide_cycle = cur.get("tide_cycle")
    tide_main = tide_state or "n/a"
    tide_sub = tide_cycle or ("No tide (freshwater)" if tide_state == "N/A" else "")

    water_temp = cur.get("water_temp_f") or cur.get("sst_f")
    if water_temp is not None:
        wt_main = f"{water_temp:.0f}°F"
        wt_sub = "Water temp / SST model"
    else:
        wt_main = "n/a"
        wt_sub = "No water temp available"

    pressure_hpa = cur.get("pressure_hpa")
    if pressure_hpa is not None:
        inhg = pressure_hpa * 0.029529983
        pr_main = f"{inhg:.2f} inHg"
        pr_sub = f"{pressure_hpa:.0f} hPa"
    else:
        pr_main = "n/a"
        pr_sub = "Pressure unavailable"

    cloud = cur.get("cloud_cover_pct")
    cloud_main = f"{cloud:.0f}%" if cloud is not None else "n/a"
    cloud_sub = "Cloud cover"

    precip = cur.get("precip_24h_in") or cur.get("precip_in")
    precip_main = f"{precip:.2f} in" if precip is not None else "n/a"
    precip_sub = "Rain last 24 h" if cur.get("precip_24h_in") is not None else "Rain rate"

    cards = [
        {"label": "Wind", "value": wind_main, "sub": wind_sub, "style": "soft"},
        {"label": "Tide", "value": tide_main, "sub": tide_sub, "style": "accent"},
        {"label": "Water Temp", "value": wt_main, "sub": wt_sub},
        {"label": "Pressure", "value": pr_main, "sub": pr_sub},
        {"label": "Cloud Cover", "value": cloud_main, "sub": cloud_sub},
        {"label": "Rain", "value": precip_main, "sub": precip_sub},
    ]

    condition_cards(cards)

    st.markdown("")
    st.write(learn.describe(cur))
    if snap["errors"]:
        st.caption("Unavailable: " + ", ".join(snap["errors"]) + " (left blank, not guessed).")

    return cur


def todays_best_section(cur: dict[str, Any], center_lat: float, center_lon: float) -> None:
    """Condensed version of your 'Today's best' tab, all on one page."""
    catches, spots = catchlog.list_catches(), catchlog.list_spots()

    section_title("Today’s game plan")

    if not catches and not spots:
        st.info(
            "Once you mark some structure and log a few catches, this page will start ranking "
            "your spots and hotspots for today's conditions."
        )
        return

    c1, c2, c3 = st.columns([1.4, 1.4, 1.0])
    sp_opts = ["Any"] + sorted({c["species"] for c in catches})
    sp = c1.selectbox("Target species (from your history)", sp_opts, key="reef_sp")
    clarity = c2.selectbox("Water clarity today", ["Clear", "Stained / Choppy"], key="reef_clarity")
    radius = c3.slider("Within (NM)", 5, 300, 50, key="reef_rad")

    pool = [c for c in catches if sp == "Any" or c["species"] == sp]

    near_spots = [s for s in spots if learn._hav_nm(center_lat, center_lon, s["lat"], s["lon"]) <= radius]

    map_col, list_col = st.columns([3, 2])

    with map_col:
        st.subheader("Your marked spots (ranked for today)")

        if not near_spots:
            st.info("No marked spots in this radius yet. Use 'Add structure' or mark them on your map.")
        else:
            ranked_for_map = structure.rank_spots(near_spots, pool, cur, clarity)
            scores = {r["spot"]["id"]: r["score"] for r in ranked_for_map}

            fmap = _make_map_full(
                center=(center_lat, center_lon),
                zoom=11,
                spots=near_spots,
                catches=pool,
                scores=scores,
                pending=None,
                fit=True,
            )
            st_folium(fmap, height=420, use_container_width=True, key="reef_map", returned_objects=[])
            st.caption(
                "Green ≥65, orange ≥45, gray below. Blue dots are your catches. "
                "Scores blend rule-of-thumb structure behavior with how your own catch "
                "history matches today's conditions."
            )

    with list_col:
        if near_spots:
            st.subheader("Spot breakdown")
            ranked = structure.rank_spots(near_spots, pool, cur, clarity)
            for i, r in enumerate(ranked[:6], start=1):
                s = r["spot"]
                title = s["name"] or s["structure"]
                st.markdown(
                    f"**#{i} — {title}**  \n"
                    f"Score: {r['score']} · {s['structure']}  \n"
                    f"{s['lat']:.4f}, {s['lon']:.4f}"
                )
                lines = []
                if r["pros"]:
                    lines.append("• " + "; ".join(r["pros"]))
                if r["cons"]:
                    lines.append("_Working against it_: " + "; ".join(r["cons"]))
                if r["n_near"]:
                    lines.append(
                        f"Your history: {r['n_near']} catches within ~0.25 NM, "
                        f"{r['n_similar']} in conditions like today "
                        f"(history score {r['learned_score']}, rules score {r['rule_score']})."
                    )
                else:
                    lines.append("No catches logged here yet — rules-based score only.")
                if r["baits"]:
                    lines.append("Baits that worked here: " + "; ".join(r["baits"]))
                st.caption("  \n".join(lines))
                st.markdown("---")

    section_title("What to look for today (structure types)")
    ranked_types = structure.rank_types(cur, clarity)
    for r in ranked_types[:5]:
        with st.expander(f"{r['name']}  ·  {r['score']}", expanded=False):
            st.write(r["look"])
            if r["pros"]:
                st.markdown("**Why today:** " + "; ".join(r["pros"]))
            if r["cons"]:
                st.markdown("**Watch out:** " + "; ".join(r["cons"]))
    st.caption(
        "These scores are rule-of-thumb based on tide, flow, wind, temperature and light "
        "and are not yet tuned to your specific bay depth or shoreline data. "
        "Your catch history is what makes the spot ranking smarter over time."
    )

    if pool:
        section_title("Your catch hotspots (learned from your data)")
        recs = learn.recommend(
            catches,
            cur,
            species=None if sp == "Any" else sp,
            center=(center_lat, center_lon),
            max_dist_nm=float(radius),
        )
        if not recs:
            st.caption("No clear hotspots yet under conditions like today — keep logging trips.")
        for i, r in enumerate(recs[:5], start=1):
            bc = r["best_catch"]
            st.markdown(
                f"**#{i} — Score {r['score']}**  \n"
                f"{r['lat']:.4f}, {r['lon']:.4f} · {r['n_catches']} catches here "
                f"({r['n_similar']} in similar conditions) · Confidence {r['confidence']}"
            )
            st.caption("Species: " + ", ".join(f"{k} ×{v}" for k, v in r["species"].items()))
            if r["why"]:
                st.markdown(
                    f"_Closest past catch_ ({bc['caught_dt']:%b %d, %Y}, "
                    f"match {r['best_similarity']:.0%}):"
                )
                for line in r["why"]:
                    st.markdown(f"- {line}")
            if r["top_baits"]:
                st.markdown("Baits that worked here: " + "; ".join(b for b, _ in r["top_baits"]))
            st.markdown("---")


def quick_history_section() -> None:
    """Compact recent catches list at bottom of page."""
    catches = catchlog.list_catches()
    if not catches:
        return
    tz, _ = viewer_tz()
    section_title("Recent catches")

    for c in catches[-8:][::-1]:
        when = c["caught_dt"].astimezone(tz)
        length = f"{c['length_in']} in" if c["length_in"] else ""
        bait = c["bait_name"] or c["bait_type"]
        st.markdown(
            f'<div class="reef-list-item">'
            f"#{c['id']} · {when:%Y-%m-%d %H:%M} · {c['species']} "
            f"· {length} · {bait}</div>",
            unsafe_allow_html=True,
        )
        st.markdown(
            f'<div class="reef-list-sub">'
            f"{c['lat']:.4f}, {c['lon']:.4f}</div>",
            unsafe_allow_html=True,
        )


# -------------------------------------------------------------------
# MAIN
# -------------------------------------------------------------------

def main() -> None:
    # Display mode toggle
    with st.sidebar:
        st.markdown("#### Display mode")
        day_mode = st.toggle("Daylight mode (bright for sun)", value=False, key="reef_day_mode")

    apply_global_styles(day_mode=day_mode)

    # Check DB connectivity first
    db_ok = True
    try:
        backend = catchlog.backend()
        catchlog.list_spots()  # force connection
    except Exception as e:
        db_ok = False
        _db_problem(e)

    if not db_ok:
        st.stop()

    # Determine home center from your saved spots and catches
    spots, catches = catchlog.list_spots(), catchlog.list_catches()
    center_lat, center_lon = _home_center(spots, catches)
    if not spots and not catches:
        center_lat, center_lon = DEFAULT_LAT, DEFAULT_LON

    # HEADER
    header(center_lat, center_lon, day_mode)

    # QUICK ACTIONS
    action_panel()

    # CONDITIONS NOW
    cur = conditions_section(center_lat, center_lon)

    st.divider()

    # TODAY'S BEST
    todays_best_section(cur, center_lat, center_lon)

    st.divider()

    # QUICK HISTORY
    quick_history_section()


if __name__ == "__main__":
    main()
