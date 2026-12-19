"""Tests for today's recommended spots and the layered Conditions map."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import folium

from fishing import mapview, today

NOW = {"water_temp_f": 72.0, "air_temp_f": 75.0, "wind_mph": 8.0, "wind_dir_deg": 150.0,
       "pressure_d3": -0.5, "cloud_pct": 40.0, "tide_state": "Outgoing",
       "tide_cycle": "Spring Tide", "light_window": "Dawn"}


def spot(i, structure, lat=28.60, lon=-95.90, name=None):
    return {"id": i, "name": name or f"Spot {i}", "structure": structure, "lat": lat,
            "lon": lon, "faces": None, "notes": ""}


def catch(lat, lon, *, species="Red Drum (Redfish)", days_ago=10, cond=None):
    when = datetime.now(timezone.utc) - timedelta(days=days_ago)
    return {"lat": lat, "lon": lon, "species": species, "caught_dt": when,
            "caught_at": when.isoformat(), "conditions": dict(cond or NOW),
            "bait_name": "Live shrimp", "bait_type": "Live bait", "color": "", "water_type": "Saltwater"}


def test_empty_database_does_not_crash():
    recs, notes = today.recommended_spots([], [], NOW, species="Red Drum (Redfish)",
                                          center=(28.6, -95.9), max_dist_nm=5)
    assert recs == []
    assert notes


def test_no_conditions_means_no_recommendations():
    recs, notes = today.recommended_spots([spot(1, "Granite jetties & rock riprap")], [], {})
    assert recs == [] and "unavailable" in notes[0]


def test_spots_without_catch_history_use_rules():
    spots = [spot(1, "Tidal passes & cuts"), spot(2, "Docks, piers, bulkheads & bridges", lat=28.61)]
    recs, notes = today.recommended_spots(spots, [], NOW, center=(28.6, -95.9), max_dist_nm=5)
    assert recs and all(r["kind"] == "marked spot" for r in recs)
    assert recs == sorted(recs, key=lambda r: r["score"], reverse=True)
    assert any("No catches logged" in n for n in notes)


def test_imported_free_form_type_is_scored_as_known_structure():
    assert today.scoring_type("Jetty") == "Granite jetties & rock riprap"
    assert today.scoring_type("Oyster reef") == "Oyster reefs & scattered shell"
    assert today.scoring_type("Wreck") == "Artificial reefs & living shorelines"
    assert today.scoring_type("Totally new type") == "Totally new type"
    recs, _ = today.recommended_spots([spot(1, "Jetty")], [], NOW)
    assert recs[0]["structure"] == "Jetty"          # shows the user's own label


def test_catch_history_adds_hotspot_where_no_spot_is_marked():
    catches = [catch(28.70, -95.80, days_ago=d) for d in (5, 20, 40)]
    recs, _ = today.recommended_spots([], catches, NOW, species="Red Drum (Redfish)",
                                      center=(28.7, -95.8), max_dist_nm=5)
    assert recs and recs[0]["kind"] == "catch history"
    assert recs[0]["baits"] and recs[0]["species"]


def test_hotspot_on_top_of_marked_spot_is_merged_not_duplicated():
    catches = [catch(28.60, -95.90, days_ago=d) for d in (3, 9, 30)]
    recs, _ = today.recommended_spots([spot(1, "Tidal passes & cuts")], catches, NOW,
                                      species="Red Drum (Redfish)")
    assert len(recs) == 1 and recs[0]["kind"] == "marked spot"
    assert recs[0]["n_near"] == 3 and recs[0]["baits"]


def test_far_spots_and_other_species_are_excluded():
    far = spot(1, "Tidal passes & cuts", lat=30.0, lon=-90.0)
    recs, notes = today.recommended_spots([far], [catch(28.6, -95.9, species="Flounder")], NOW,
                                          species="Red Drum (Redfish)",
                                          center=(28.6, -95.9), max_dist_nm=5)
    assert recs == []
    assert any("No logged catches for" in n for n in notes)


def test_partial_conditions_still_score():
    recs, _ = today.recommended_spots([spot(1, "Tidal passes & cuts")], [], {"tide_state": "Incoming"})
    assert recs


def test_map_has_both_layers_legend_and_matching_sizes():
    spots = [spot(1, "Jetty", name="North <b>jetty</b>")]
    recs, _ = today.recommended_spots(spots, [], NOW)
    fmap = mapview.build_map(lat=28.6, lon=-95.9, radius_nm=5, heat_points=[], top_spots=[],
                             marked_spots=spots, catches=[catch(28.6, -95.9)], recommended=recs)
    page = fmap.get_root().render()
    layers = [c.layer_name for c in fmap._children.values() if isinstance(c, folium.FeatureGroup)]
    assert layers == ["Marked spots (background)", "My catches", "Recommended today"]
    assert "Marked spots (background)" in page and "Recommended today" in page
    assert "My catches" in page
    assert '"radius": 4' in page and '"radius": 9' in page
    assert "#f59e0b" in page and "#94a3b8" in page
    # legend swatches are built from the same style dicts (diameter = 2*radius + stroke)
    assert "width:9px;height:9px" in page and "width:20px;height:20px" in page
    assert "North <b>jetty</b>" not in page          # names are escaped


def test_map_without_saved_data_has_no_legend_and_no_crash():
    page = mapview.build_map(lat=28.6, lon=-95.9, radius_nm=5, heat_points=[], top_spots=[]
                             ).get_root().render()
    assert "Recommended today" not in page and "Marked spots" not in page


# ---------- no search ring, all spots shown, bad rows, call-shape ----------

def _page(**kw):
    fmap = mapview.build_map(lat=28.6, lon=-95.9, radius_nm=5, heat_points=[], top_spots=[], **kw)
    return fmap, fmap.get_root().render()


def test_map_draws_no_search_ring():
    _, page = _page(marked_spots=[spot(1, "Jetty")])
    assert "L.circle(" not in page                      # circleMarker( is fine, circle( is the ring
    assert "Search radius" not in page


def test_every_saved_spot_is_drawn_even_far_from_center():
    far = [spot(i, "Jetty", lat=28.6 + i * 0.5, lon=-95.9 + i * 0.5) for i in range(1, 6)]
    _, page = _page(marked_spots=far + [spot(9, "Jetty")])
    assert page.count("L.circleMarker(") == 6
    assert "Marked spot (6)" in page


def test_map_skips_rows_without_a_usable_location():
    bad = [spot(1, "Jetty", lat=None), spot(2, "Jetty", lon=float("nan")),
           spot(3, "Jetty", lat=999), spot(4, "Jetty", lat="x"), spot(5, "Jetty")]
    _, page = _page(marked_spots=bad, catches=[{"species": "x", "lat": None, "lon": None}])
    assert page.count("L.circleMarker(") == 1
    assert "Marked spot (1)" in page


def test_fit_all_zooms_to_include_every_spot():
    far = [spot(1, "Jetty", lat=29.4, lon=-94.8)]
    _, normal = _page(marked_spots=far)
    _, fitted = _page(marked_spots=far, fit_all=True)
    assert "fitBounds" not in normal and "fitBounds" in fitted


def test_recommended_spots_accepts_the_arguments_app_py_passes():
    import inspect
    inspect.signature(today.recommended_spots).bind(
        [], [], {}, clarity="Clear", species=["Flounder"], profiles={},
        center=(28.6, -95.9), max_dist_nm=5.0)


def test_recommended_spots_never_raises_on_none_or_bad_rows():
    recs, notes = today.recommended_spots(None, None, None)
    assert recs == [] and notes
    spots = [spot(1, "Tidal passes & cuts"), spot(2, "Jetty", lat=None), {"lat": "x", "lon": 1}]
    catches = [catch(28.6, -95.9),
               {**catch(28.6, -95.9), "caught_dt": None},       # no date
               {**catch(28.6, -95.9), "conditions": None},      # no conditions
               {"species": "Flounder", "lat": None, "lon": None}]
    recs, notes = today.recommended_spots(spots, catches, NOW, species=["Red Drum (Redfish)"],
                                          center=(28.6, -95.9), max_dist_nm=5)
    assert recs and recs[0]["name"] == "Spot 1"
    assert any("skipped" in n for n in notes)


def test_no_qualifying_spot_gives_a_notice_not_an_error():
    recs, notes = today.recommended_spots([spot(1, "Tidal passes & cuts", lat=40, lon=-70)], [], NOW,
                                          center=(28.6, -95.9), max_dist_nm=5)
    assert recs == [] and any("scores" in n for n in notes)


# ---------- importing ----------

def test_save_spots_validates_dedupes_and_tags_source(monkeypatch):
    from fishing import catchlog, import_ui
    store: list[dict] = []
    monkeypatch.setattr(catchlog, "list_spots", lambda: list(store))
    monkeypatch.setattr(catchlog, "add_spot", lambda **kw: store.append(kw))
    rows = [
        {"name": "A", "structure": "Jetty", "lat": 28.6, "lon": -95.9, "notes": "n", "source": "f.xlsx"},
        {"name": "A", "structure": "Jetty", "lat": 28.6, "lon": -95.9, "notes": "", "source": "f.xlsx"},
        {"name": "B", "structure": "", "lat": 28.7, "lon": -95.8, "notes": "", "source": ""},
        {"name": "C", "structure": "Jetty", "lat": None, "lon": -95.8},
        {"name": "D", "structure": "Jetty", "lat": float("nan"), "lon": -95.8},
        {"name": "E", "structure": "Jetty", "lat": 99.0, "lon": -95.8},
        {"name": "", "structure": "Jetty", "lat": 28.6, "lon": -95.8},
    ]
    added, dupes, invalid = import_ui.save_spots(rows)
    assert (added, dupes, invalid) == (2, 1, 4)
    assert all(isinstance(r["lat"], float) and r["structure"] for r in store)
    assert today.spot_source({"notes": store[0]["notes"]}) == "imported"
    assert store[1]["structure"] == import_ui.UNSPECIFIED
