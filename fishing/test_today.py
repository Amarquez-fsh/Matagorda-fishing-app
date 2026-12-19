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
