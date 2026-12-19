"""Map for the Conditions page: satellite base, saved/marked spots as a quiet background layer,
today's recommended spots as a slightly larger amber foreground layer, catch pins, and
(optional) top-5 zone markers and the condition heat layer.

There is deliberately NO search-radius ring: the map shows the general bay area only."""
from __future__ import annotations

import html
from typing import Any

import folium
from folium.plugins import HeatMap

from fishing import basemaps
from fishing.coords import as_point

# Marker styles. The legend is generated from these same dicts, so it always matches the map.
MARKED_STYLE = dict(
    radius=3,
    color="#64748b",
    weight=1,
    opacity=0.45,
    fill_color="#94a3b8",
    fill_opacity=0.35,
)  # small, muted, low-contrast background dots
CATCH_STYLE = dict(
    radius=5,
    color="#ffffff",
    weight=1,
    opacity=1.0,
    fill_color="#1e66f5",
    fill_opacity=0.95,
)  # same as the catch log map
RECOMMENDED_STYLE = dict(
    radius=7,
    color="#ffffff",
    weight=2,
    opacity=1.0,
    fill_color="#f59e0b",
    fill_opacity=0.95,
)  # slightly larger, contrasting amber / gold


def _rgba(hex_color: str, alpha: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i: i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{alpha})"


def _swatch(style: dict[str, Any]) -> str:
    """A CSS circle with the same diameter, border, fill and opacity as the map marker."""
    d = 2 * style["radius"] + style["weight"]
    return (
        f"<span style='display:inline-block;box-sizing:border-box;width:{d}px;height:{d}px;"
        f"border-radius:50%;border:{style['weight']}px solid "
        f"{_rgba(style['color'], style['opacity'])};"
        f"background:{_rgba(style['fill_color'], style['fill_opacity'])};"
        "vertical-align:middle'></span>"
    )


def _legend_html(items: list[tuple[str, str]]) -> str:
    rows = "".join(
        f"<div style='display:flex;align-items:center;margin:3px 0'>"
        f"<span style='display:inline-flex;width:22px;justify-content:center'>{sw}</span>"
        f"<span>{html.escape(label)}</span></div>"
        for sw, label in items
    )
    return (
        "<div style='position:fixed;bottom:24px;left:10px;z-index:9999;background:"
        "rgba(255,255,255,0.92);color:#1f2937;font:12px/1.2 sans-serif;padding:6px 9px;"
        f"border-radius:6px;box-shadow:0 1px 4px rgba(0,0,0,0.35)'>{rows}</div>"
    )


def _recommended_popup(rank: int, r: dict[str, Any]) -> str:
    e = html.escape
    title = e(str(r.get("name") or "Recommended spot"))
    parts = [f"<b>#{rank} {title}: score {r.get('score', 0)}</b>"]
    sub = e(str(r["structure"])) + " · " if r.get("structure") else ""
    parts.append(f"{sub}{e(str(r.get('kind') or 'spot'))}")
    if r.get("confidence"):
        parts.append(f"Confidence: {e(str(r['confidence']))}")
    if r.get("species"):
        parts.append("<b>Caught here:</b> " + e(", ".join(map(str, r["species"]))))
    if r.get("baits"):
        parts.append("<b>Worked in similar conditions:</b> " + e("; ".join(map(str, r["baits"]))))
    if r.get("why"):
        parts.append("<b>Why today:</b> " + e("; ".join(map(str, r["why"]))))
    if r.get("cons"):
        parts.append("<b>Watch out:</b> " + e("; ".join(map(str, r["cons"]))))
    if r.get("n_near"):
        parts.append(
            f"{r['n_near']} logged catches nearby, {r.get('n_similar', 0)} in conditions like today's"
        )
    if r.get("notes"):
        parts.append(f"Note: {e(str(r['notes']))}")
    parts.append(f"{r['lat']:.5f}, {r['lon']:.5f}")
    return "<br>".join(parts)


def build_map(
    *,
    lat: float,
    lon: float,
    radius_nm: float = 5.0,
    heat_points: list[list[float]] | None = None,
    top_spots: list[dict[str, Any]] | None = None,
    zoom: int | None = None,
    marked_spots: list[dict[str, Any]] | None = None,
    catches: list[dict[str, Any]] | None = None,
    recommended: list[dict[str, Any]] | None = None,
    fit_all: bool = False,
) -> folium.Map:
    """All arguments except lat/lon are optional and None/empty safe.

    `radius_nm` is accepted for compatibility but no longer draws a ring or drives the zoom:
    the map always opens on the general bay area (zoom 11) unless `zoom` or `fit_all` says
    otherwise."""
    fmap = folium.Map(location=[lat, lon], zoom_start=zoom or 11, tiles=None, max_zoom=21)
    basemaps.add_basemaps(fmap)
    folium.Marker(
        [lat, lon],
        tooltip="Map center",
        icon=folium.Icon(color="blue", icon="crosshairs", prefix="fa"),
    ).add_to(fmap)
    bounds: list[list[float]] = [[lat, lon]]
    legend: list[tuple[str, str]] = []

    if heat_points:
        heat = folium.FeatureGroup(name="Condition heat (not surveyed)", show=False)
        HeatMap(heat_points, radius=26, blur=22, min_opacity=0.25).add_to(heat)
        heat.add_to(fmap)

    # Background: EVERY saved / imported spot, small and quiet. Added first so it sits under
    # everything else.
    pts = [(sp, as_point(sp)) for sp in (marked_spots or [])]
    pts = [(sp, p) for sp, p in pts if p]
    if pts:
        bg = folium.FeatureGroup(name="Saved / imported spots (background)", show=True)
        for sp, p in pts:
            label = html.escape(str(sp.get("name") or sp.get("structure") or "Marked spot"))
            kind = html.escape(str(sp.get("structure") or ""))
            folium.CircleMarker(
                list(p),
                fill=True,
                tooltip=f"{label} · {kind}" if kind and kind != label else label,
                **MARKED_STYLE,
            ).add_to(bg)
            bounds.append(list(p))
        bg.add_to(fmap)
        legend.append((_swatch(MARKED_STYLE), f"Saved / imported spot ({len(pts)})"))

    cs = [(c, as_point(c)) for c in (catches or [])]
    cs = [(c, p) for c, p in cs if p]
    if cs:
        fc = folium.FeatureGroup(name="My catches", show=True)
        for c, p in cs:
            when = c.get("caught_dt")
            stamp = f" · {when:%b %d, %Y}" if when else ""
            folium.CircleMarker(
                list(p),
                fill=True,
                tooltip=f"{html.escape(str(c.get('species', 'Catch')))}{stamp}",
                **CATCH_STYLE,
            ).add_to(fc)
            bounds.append(list(p))
        fc.add_to(fmap)
        legend.append((_swatch(CATCH_STYLE), f"Logged catch ({len(cs)})"))

    # Foreground: today's recommendations, added last so they draw on top.
    rs = [(r, as_point(r)) for r in (recommended or [])]
    rs = [(r, p) for r, p in rs if p]
    if rs:
        fg = folium.FeatureGroup(name="Recommended today", show=True)
        for i, (r, p) in enumerate(rs, start=1):
            r2 = {**r, "lat": p[0], "lon": p[1], "score": r.get("score", 0),
                  "kind": r.get("kind") or "spot"}
            folium.CircleMarker(
                list(p),
                fill=True,
                tooltip=f"#{i} · score {r2['score']} · {html.escape(str(r2.get('name') or ''))}",
                popup=folium.Popup(_recommended_popup(i, r2), max_width=300),
                **RECOMMENDED_STYLE,
            ).add_to(fg)
            bounds.append(list(p))
        fg.add_to(fmap)
        legend.append((_swatch(RECOMMENDED_STYLE), f"Recommended today ({len(rs)})"))

    zones = folium.FeatureGroup(name="Top 5 zones", show=True)
    for i, sp in enumerate((top_spots or [])[:5], start=1):
        if not as_point(sp):
            continue
        body = (
            f"<b>#{i}: score {sp['score']}</b><br>{html.escape(str(sp['structure']))}<br>"
            f"{sp['cardinal']} of center, {sp['dist_nm']} NM<br>"
            f"Typical depth about {sp['depth_ft']} ft (estimate)"
        )
        folium.Marker(
            [sp["lat"], sp["lon"]],
            tooltip=f"#{i} · {sp['score']}",
            popup=folium.Popup(body, max_width=260),
            icon=folium.Icon(color="orange", icon="star", prefix="fa"),
        ).add_to(zones)
    if top_spots:
        zones.add_to(fmap)

    if fit_all and len(bounds) > 1:
        fmap.fit_bounds(bounds, padding=(30, 30))
    if legend:
        fmap.get_root().html.add_child(folium.Element(_legend_html(legend)))
    basemaps.finish(fmap)
    return fmap
