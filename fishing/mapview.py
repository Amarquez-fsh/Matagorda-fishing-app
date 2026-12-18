"""Map for the Conditions page: satellite base, search-radius circle, top-5 zone markers, and
the (optional, off by default) condition heat layer."""
from __future__ import annotations

import html
from typing import Any

import folium
from folium.plugins import HeatMap

from fishing import basemaps

NM_TO_M = 1852.0


def build_map(
    *,
    lat: float,
    lon: float,
    radius_nm: float,
    heat_points: list[list[float]],
    top_spots: list[dict[str, Any]],
    zoom: int | None = None,
) -> folium.Map:
    if zoom is None:  # wider radius, wider view
        zoom = 13 if radius_nm <= 1.5 else 12 if radius_nm <= 4 else 11 if radius_nm <= 9 else 10
    fmap = folium.Map(location=[lat, lon], zoom_start=zoom, tiles=None, max_zoom=21)
    basemaps.add_basemaps(fmap)

    folium.Circle(
        [lat, lon], radius=radius_nm * NM_TO_M, color="#ffffff", weight=2, fill=False,
        dash_array="6 6", tooltip=f"Search radius: {radius_nm:g} NM",
    ).add_to(fmap)
    folium.Marker(
        [lat, lon], tooltip="Search center",
        icon=folium.Icon(color="blue", icon="crosshairs", prefix="fa"),
    ).add_to(fmap)

    if heat_points:
        heat = folium.FeatureGroup(name="Condition heat (not surveyed)", show=False)
        HeatMap(heat_points, radius=26, blur=22, min_opacity=0.25).add_to(heat)
        heat.add_to(fmap)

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
    zones.add_to(fmap)

    basemaps.finish(fmap)
    return fmap
