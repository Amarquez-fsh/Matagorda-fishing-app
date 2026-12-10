"""Folium map construction."""
from __future__ import annotations

from typing import Any

import folium
from folium.plugins import HeatMap




def build_map(
    *,
    lat: float,
    lon: float,
    radius_nm: float,
    heat_points: list[list[float]],
    top_spots: list[dict[str, Any]],
) -> folium.Map:
    zoom = 13 if radius_nm <= 2 else 12 if radius_nm <= 5 else 11 if radius_nm <= 10 else 10
    m = folium.Map(location=[lat, lon], zoom_start=zoom, tiles=None, control_scale=True)
    folium.TileLayer("OpenStreetMap", name="Street map").add_to(m)
    folium.TileLayer(
        tiles=(
            "https://server.arcgisonline.com/ArcGIS/rest/services/"
            "World_Imagery/MapServer/tile/{z}/{y}/{x}"
        ),
        attr="Tiles © Esri — Source: Esri, Maxar, Earthstar Geographics",
        name="Satellite",
    ).add_to(m)

    HeatMap(
        heat_points,
        name="Estimated suitability",
        radius=38,
        blur=28,
        min_opacity=0.35,
    ).add_to(m)

    folium.Marker(
        [lat, lon],
        tooltip="Search center",
        icon=folium.Icon(color="blue", icon="anchor", prefix="fa"),
    ).add_to(m)
    folium.Circle(
        [lat, lon],
        radius=radius_nm * 1852.0,
        color="#3b82f6",
        weight=1,
        fill=False,
        tooltip=f"{radius_nm:g} NM search radius",
    ).add_to(m)

    for i, sp in enumerate(top_spots, start=1):
        folium.CircleMarker(
            [sp["lat"], sp["lon"]],
            radius=9,
            color="#f59e0b",
            fill=True,
            fill_opacity=0.9,
            tooltip=f"#{i}: look for {sp['structure'].lower()} (score {sp['score']})",
            popup=folium.Popup(sp["reason"], max_width=320),
        ).add_to(m)

    folium.LayerControl(collapsed=False).add_to(m)
    return m
