"""Folium map: a normal street/satellite map with your logged catches and learned spots.
No heat map and no generated search zones; everything drawn comes from catches you logged."""
from __future__ import annotations

import html
from typing import Any

import folium

from fishing.geo import calc_nm, cardinal

AREA_NM = 50.0   # "general area": catches this close count as being in your area


def _cond_line(c: dict[str, Any]) -> str:
    f = c.get("conditions") or {}
    bits = []
    if f.get("water_temp_f") is not None:
        bits.append(f"water {f['water_temp_f']:.0f}°F")
    if f.get("wind_mph") is not None:
        d = f" {cardinal(f['wind_dir_deg'])}" if f.get("wind_dir_deg") is not None else ""
        bits.append(f"wind {f['wind_mph']:.0f} mph{d}")
    if f.get("tide_state"):
        bits.append(f"{f['tide_state'].lower()} tide")
    return ", ".join(bits)


def build_map(
    *,
    lat: float,
    lon: float,
    catches: list[dict[str, Any]],
    learned: list[dict[str, Any]],
    tz: Any = None,
) -> folium.Map:
    m = folium.Map(location=[lat, lon], zoom_start=11, tiles=None, control_scale=True)
    folium.TileLayer("OpenStreetMap", name="Street map").add_to(m)
    folium.TileLayer(
        tiles=("https://server.arcgisonline.com/ArcGIS/rest/services/"
               "World_Imagery/MapServer/tile/{z}/{y}/{x}"),
        attr="Tiles © Esri — Source: Esri, Maxar, Earthstar Geographics",
        name="Satellite",
    ).add_to(m)

    folium.Marker([lat, lon], tooltip="Your area",
                  icon=folium.Icon(color="blue", icon="anchor", prefix="fa")).add_to(m)

    catch_layer = folium.FeatureGroup(name="Your logged catches").add_to(m)
    for c in catches:
        when = c["caught_dt"].astimezone(tz) if tz else c["caught_dt"]
        bait = " ".join(x for x in (c.get("color"), c.get("bait_name") or c.get("bait_type")) if x)
        lines = [f"<b>{html.escape(c['species'])}</b>", f"{when:%b %d, %Y %H:%M}"]
        if bait:
            lines.append(f"Lure/bait: {html.escape(bait)}")
        if c.get("length_in"):
            lines.append(f"Length: {c['length_in']:g} in")
        cond = _cond_line(c)
        if cond:
            lines.append(html.escape(cond))
        if c.get("notes"):
            lines.append(f"Notes: {html.escape(c['notes'])}")
        folium.Marker(
            [c["lat"], c["lon"]], tooltip=f"{c['species']}" + (f" — {bait}" if bait else ""),
            popup=folium.Popup("<br>".join(lines), max_width=300),
            icon=folium.Icon(color="darkblue", icon="fish", prefix="fa"),
        ).add_to(catch_layer)

    spot_layer = folium.FeatureGroup(name="Learned spots (matches today)").add_to(m)
    for i, r in enumerate(learned, start=1):
        color = "#16a34a" if r["score"] >= 60 else "#f59e0b" if r["score"] >= 30 else "#6b7280"
        baits = ", ".join(b for b, _ in r["top_baits"]) or "no bait logged"
        folium.CircleMarker(
            [r["lat"], r["lon"]], radius=9 + r["score"] / 10, color=color, fill=True,
            fill_opacity=0.35,
            tooltip=f"#{i}: match {r['score']} ({r['n_catches']} catches)",
            popup=folium.Popup(
                f"<b>#{i}: match {r['score']}</b><br>{r['n_similar']} of {r['n_catches']} catches "
                f"in conditions like now<br>Baits: {html.escape(baits)}", max_width=260),
        ).add_to(spot_layer)

    # frame your area plus whatever catches are around it
    near = [[c["lat"], c["lon"]] for c in catches if calc_nm(lat, lon, c["lat"], c["lon"]) <= AREA_NM]
    if near:
        m.fit_bounds([[lat, lon], *near], max_zoom=13, padding=(30, 30))

    folium.LayerControl(collapsed=False).add_to(m)
    return m
