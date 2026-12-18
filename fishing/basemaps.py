"""Satellite base maps + switchable overlays for folium.

Catches/markers live in their own FeatureGroup and are stored by lat/lon, so changing or
refreshing imagery never moves or removes them. Call add_basemaps() right after creating the
map with tiles=None, add your own markers, then call finish() last.

    fmap = folium.Map(location=[lat, lon], zoom_start=11, tiles=None)
    basemaps.add_basemaps(fmap)
    catches = folium.FeatureGroup(name="My catches", show=True)
    ... add markers to `catches` ...
    catches.add_to(fmap)
    basemaps.finish(fmap)
"""
from __future__ import annotations

from datetime import date, timedelta

import folium

ESRI = "https://server.arcgisonline.com/ArcGIS/rest/services"
GIBS = "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best"


def add_basemaps(fmap: folium.Map, *, gibs_date: date | None = None) -> None:
    """Base layers (pick one) and overlays (toggle on top). Imagery is drawn under markers."""
    # Base: high-resolution satellite mosaic. Best for structure: sandbars, cuts, oyster beds,
    # grass, drop-offs visible in clear shallow water. Upscales past native zoom instead of
    # going blank.
    folium.TileLayer(
        tiles=f"{ESRI}/World_Imagery/MapServer/tile/{{z}}/{{y}}/{{x}}",
        attr="Imagery: Esri, Maxar, Earthstar Geographics, USDA, USGS",
        name="Satellite (high-res)", max_zoom=21, max_native_zoom=19, show=True,
    ).add_to(fmap)
    folium.TileLayer(
        tiles="https://tile.openstreetmap.org/{z}/{x}/{y}.png",
        attr="© OpenStreetMap contributors", name="Street map", show=False,
    ).add_to(fmap)

    # Overlay: place names / roads on top of satellite.
    folium.TileLayer(
        tiles=f"{ESRI}/Reference/World_Boundaries_and_Places/MapServer/tile/{{z}}/{{y}}/{{x}}",
        attr="Esri", name="Place names", overlay=True, show=False, max_zoom=21, max_native_zoom=19,
    ).add_to(fmap)

    # Overlay: NOAA nautical chart (depth soundings, channels, shoals).
    folium.TileLayer(
        tiles="https://tileservice.charts.noaa.gov/tiles/50000_1/{z}/{x}/{y}.png",
        attr="NOAA Office of Coast Survey", name="NOAA nautical chart", overlay=True,
        show=False, opacity=0.75, max_zoom=21, max_native_zoom=16,
    ).add_to(fmap)

    # Overlays: NASA GIBS daily imagery. Coarse (~250 m to 1 km) but genuinely recent, and
    # good for seeing muddy river plumes, clean/dirty water edges and sea surface temp breaks.
    day = (gibs_date or date.today() - timedelta(days=1)).isoformat()
    for label, layer, level, ext in (
        ("Daily true color, VIIRS (NASA)", "VIIRS_SNPP_CorrectedReflectance_TrueColor",
         "GoogleMapsCompatible_Level9", "jpg"),
        ("Sea surface temp, daily (NASA MUR)", "GHRSST_L4_MUR_Sea_Surface_Temperature",
         "GoogleMapsCompatible_Level7", "png"),
    ):
        folium.TileLayer(
            tiles=f"{GIBS}/{layer}/default/{day}/{level}/{{z}}/{{y}}/{{x}}.{ext}",
            attr=f"NASA GIBS, {day}", name=label, overlay=True, show=False,
            opacity=0.8 if ext == "png" else 1.0,
            max_zoom=21, max_native_zoom=int(level[-1]),
        ).add_to(fmap)


def finish(fmap: folium.Map) -> None:
    """Add the layer switcher. Call after all layers and markers are added."""
    folium.LayerControl(collapsed=True, position="topright").add_to(fmap)
