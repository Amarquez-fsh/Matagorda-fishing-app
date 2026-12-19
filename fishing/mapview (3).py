"""Map for the Conditions page: satellite base (no search ring), saved/marked spots as a
quiet background layer, today's recommended spots as a bold foreground layer, catch pins, and
(optional) top-5 zone markers and the condition heat layer."""
from __future__ import annotations

import html
import math
from typing import Any

import folium
from folium.plugins import HeatMap

from fishing import basemaps
from fishing.today import spot_source

# Marker styles. The legend is generated from these same dicts, so it always matches the map.
MARKED_STYLE = dict(radius=4, color="#475569", weight=1, opacity=0.7,
                    fill_color="#94a3b8", fill_opacity=0.45)       # quiet slate dots
CATCH_STYLE = dict(radius=5, color="#ffffff", weight=1, opacity=1.0,
                   fill_color="#1e66f5", fill_opacity=0.95)         # same as the catch log map
RECOMMENDED_STYLE = dict(radius=9, color="#ffffff", weight=2, opacity=1.0,
                         fill_color="#f59e0b", fill_opacity=0.95)   # bold amber


def _rgba(hex_color: str, alpha: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{alpha})"


def _swatch(style: dict[str, Any]) -> str:
    """A CSS circle with the same diameter, border, fill and opacity as the map marker."""
    d = 2 * style["radius"] + style["weight"]
    return (f"<span style='display:inline-block;box-sizing:border-box;width:{d}px;height:{d}px;"
            f"border-radius:50%;border:{style['weight']}px solid "
            f"{_rgba(style['color'], style['opacity'])};"
            f"background:{_rgba(style['fill_color'], style['fill_opacity'])};"
            "vertical-align:middle;margin-right:6px'></span>")


def _legend_html(items: list[tuple[str, str]]) -> str:
    rows = "".join(
        f"<div style='display:flex;align-items:center;margin:3px 0'>"
        f"<span style='display:inline-flex;width:22px;justify-content:center'>{sw}</span>"
        f"<span>{html.escape(label)}</span></div>" for sw, label in items)
    return ("<div style='position:fixed;bottom:24px;left:10px;z-index:9999;background:"
            "rgba(255,255,255,0.92);color:#1f2937;font:12px/1.2 sans-serif;padding:6px 9px;"
            f"border-radius:6px;box-shadow:0 1px 4px rgba(0,0,0,0.35)'>{rows}</div>")


def _recommended_popup(rank: int, r: dict[str, Any]) -> str:
    e = html.escape
    title = e(str(r.get("name") or "Recommended spot"))
    parts = [f"<b>#{rank} {title}: score {r['score']}</b>"]
    sub = e(str(r["structure"])) + " · " if r.get("structure") else ""
    parts.append(f"{sub}{e(str(r['kind']))}")
    if r.get("confidence"):
        parts.append(f"Confidence: {e(str(r['confidence']))}")
    if r.get("species"):
        parts.append("<b>Caught here:</b> " + e(", ".join(r["species"])))
    if r.get("baits"):
        parts.append("<b>Worked in similar conditions:</b> " + e("; ".join(r["baits"])))
    if r.get("why"):
        parts.append("<b>Why today:</b> " + e("; ".join(r["why"])))
    if r.get("cons"):
        parts.append("<b>Watch out:</b> " + e("; ".join(r["cons"])))
    if r.get("n_near"):
        parts.append(f"{r['n_near']} logged catches nearby, {r['n_similar']} in conditions like today's")
    if r.get("notes"):
        parts.append(f"Note: {e(str(r['notes']))}")
    parts.append(f"{r['lat']:.5f}, {r['lon']:.5f}")
    return "<br>".join(parts)


def _valid(rows: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Rows with a real, in-range lat/lon (None, NaN or text coordinates are dropped)."""
    out = []
    for r in rows or []:
        try:
            la, lo = float(r["lat"]), float(r["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        if math.isfinite(la) and math.isfinite(lo) and -90 <= la <= 90 and -180 <= lo <= 180:
            out.append(r)
    return out


def build_map(
    *,
    lat: float,
    lon: float,
    radius_nm: float,
    heat_points: list[list[float]],
    top_spots: list[dict[str, Any]],
    zoom: int | None = None,
    marked_spots: list[dict[str, Any]] | None = None,
    catches: list[dict[str, Any]] | None = None,
    recommended: list[dict[str, Any]] | None = None,
    fit_all: bool = False,
) -> folium.Map:
    """No search ring is drawn: radius_nm only picks a starting zoom (a bay-sized view around
    lat/lon). Every saved spot is drawn wherever it is; rows without a usable lat/lon are
    skipped. fit_all zooms the view out to include every spot, catch and recommendation."""
    marked_spots = _valid(marked_spots)
    catches = _valid(catches)
    recommended = _valid(recommended)
    if zoom is None:  # wider radius, wider view
        zoom = 13 if radius_nm <= 1.5 else 12 if radius_nm <= 4 else 11 if radius_nm <= 9 else 10
    fmap = folium.Map(location=[lat, lon], zoom_start=zoom, tiles=None, max_zoom=21)
    basemaps.add_basemaps(fmap)

    folium.Marker(
        [lat, lon], tooltip="Map center",
        icon=folium.Icon(color="blue", icon="crosshairs", prefix="fa"),
    ).add_to(fmap)

    if heat_points:
        heat = folium.FeatureGroup(name="Condition heat (not surveyed)", show=False)
        HeatMap(heat_points, radius=26, blur=22, min_opacity=0.25).add_to(heat)
        heat.add_to(fmap)

    legend: list[tuple[str, str]] = []

    # Background: every saved / imported spot, small and quiet. Added first so it sits under
    # everything else.
    if marked_spots:
        bg = folium.FeatureGroup(name="Marked spots (background)", show=True)
        for sp in marked_spots:
            label = html.escape(str(sp.get("name") or sp.get("structure") or "Marked spot"))
            kind = html.escape(str(sp.get("structure") or ""))
            folium.CircleMarker(
                [sp["lat"], sp["lon"]], fill=True,
                tooltip=" · ".join(x for x in (label, kind if kind != label else "",
                                                spot_source(sp)) if x),
                **MARKED_STYLE,
            ).add_to(bg)
        bg.add_to(fmap)
        legend.append((_swatch(MARKED_STYLE), f"Marked spot ({len(marked_spots)})"))

    if catches:
        fc = folium.FeatureGroup(name="My catches", show=True)
        for c in catches:
            when = c.get("caught_dt")
            stamp = f" · {when:%b %d, %Y}" if when else ""
            folium.CircleMarker(
                [c["lat"], c["lon"]], fill=True,
                tooltip=f"{html.escape(str(c.get('species', 'Catch')))}{stamp}", **CATCH_STYLE,
            ).add_to(fc)
        fc.add_to(fmap)
        legend.append((_swatch(CATCH_STYLE), f"Logged catch ({len(catches)})"))

    # Foreground: today's recommendations, added last so they draw on top.
    if recommended:
        fg = folium.FeatureGroup(name="Recommended today", show=True)
        for i, r in enumerate(recommended, start=1):
            folium.CircleMarker(
                [r["lat"], r["lon"]], fill=True,
                tooltip=f"#{i} · score {r['score']} · {html.escape(str(r.get('name') or ''))}",
                popup=folium.Popup(_recommended_popup(i, r), max_width=300),
                **RECOMMENDED_STYLE,
            ).add_to(fg)
        fg.add_to(fmap)
        legend.append((_swatch(RECOMMENDED_STYLE), f"Recommended today ({len(recommended)})"))

    zones = folium.FeatureGroup(name="Top 5 zones", show=True)
    for i, sp in enumerate(top_spots[:5], start=1):
        body = (
            f"<b>#{i}: score {sp['score']}</b><br>{html.escape(str(sp['structure']))}<br>"
            f"{sp['cardinal']} of center, {sp['dist_nm']} NM<br>"
            f"Typical depth about {sp['depth_ft']} ft (estimate)"
        )
        folium.Marker(
            [sp["lat"], sp["lon"]], tooltip=f"#{i} · {sp['score']}",
            popup=folium.Popup(body, max_width=260),
            icon=folium.Icon(color="orange", icon="star", prefix="fa"),
        ).add_to(zones)
    if top_spots:
        zones.add_to(fmap)

    if fit_all:
        pts = [(lat, lon)] + [(r["lat"], r["lon"])
                              for grp in (marked_spots, catches, recommended) for r in grp]
        if len(pts) > 1:
            fmap.fit_bounds([[min(p[0] for p in pts), min(p[1] for p in pts)],
                             [max(p[0] for p in pts), max(p[1] for p in pts)]],
                            padding=(30, 30), max_zoom=15)

    if legend:
        fmap.get_root().html.add_child(folium.Element(_legend_html(legend)))
    basemaps.finish(fmap)
    return fmap
