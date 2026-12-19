"""Tests for the Daily report data, exports and multi-species spot ranking."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from fishing import daily, today
from fishing.species import SPECIES_DB

NOW = {"water_temp_f": 72.0, "air_temp_f": 75.0, "wind_mph": 8.0, "wind_dir_deg": 150.0,
       "pressure_d3": -0.5, "cloud_pct": 40.0, "tide_state": "Outgoing",
       "tide_cycle": "Spring Tide", "light_window": "Dawn / Civil Twilight"}
BASE = dict(zone_type="Bay / Inshore", temp_f=72.0, wind_mph=8.0, gusts_mph=14.0, wind_dir=150.0,
            cloud_pct=40.0, precip_in=0.0, pressure_hpa=1014.0, tide_state="Outgoing",
            tide_cycle="Spring Tide", moon_phase="Full Moon", light_window="Dawn / Civil Twilight")


def spot(i, structure, lat=28.60, lon=-95.90, notes=""):
    return {"id": i, "name": f"Spot {i}", "structure": structure, "lat": lat, "lon": lon,
            "faces": None, "notes": notes}


def catch(lat, lon, species="Redfish / Red Drum", days_ago=5):
    when = datetime.now(timezone.utc) - timedelta(days=days_ago)
    return {"lat": lat, "lon": lon, "species": species, "caught_dt": when,
            "caught_at": when.isoformat(), "conditions": dict(NOW), "bait_name": "Shrimp",
            "bait_type": "Live bait", "color": "chartreuse", "length_in": 26,
            "notes": "On the drain", "water_type": "Inshore"}


def _report(spots, catches, selected=("Redfish / Red Drum",), err=None):
    names = [n for n, p in SPECIES_DB.items() if p.category != "Freshwater"]
    ranked = daily.score_species(names, lat=28.6, lon=-95.9, radius_nm=5, base=BASE,
                                 temp_key="MEAS", clarity="Clear", completeness=0.9, notes=[])
    recs, notes = today.recommended_spots(
        spots, catches, NOW, clarity="Clear", species=list(selected),
        profiles={n: SPECIES_DB[n] for n in selected}, center=(28.6, -95.9), max_dist_nm=5)
    return daily.build_report(
        mode="Saltwater Mode", selected=list(selected), ranked_species=ranked, spots_recs=recs,
        spot_notes=notes, saved_spots=spots, saved_catches=catches, saved_err=err, cur=NOW,
        clarity="Clear", lat=28.6, lon=-95.9, radius_nm=5,
        val={"air_temp_f": 75, "wind_speed_mph": 8, "wind_dir_deg": 150, "wind_gusts_mph": 14,
             "pressure_hpa": 1014}, trends=None, tide_info=None, tide_state="Outgoing",
        temp_f=72.0, temp_key="MEAS", moon_phase="Full Moon",
        light_window="Dawn / Civil Twilight", errors={}, best_lines=["6 AM to 8 AM: 82% (Excellent)"],
        best_note=None, thunder_hours=0, when_text="Saturday, December 19, 2026", tz=None)


def test_spot_source_reads_import_tag():
    assert today.spot_source(spot(1, "Jetty", notes="x [Imported from a.csv]")) == "imported"
    assert today.spot_source(spot(2, "Jetty", notes="by hand")) == "marked"
    assert today.spot_source({"notes": None}) == "marked"


def test_multi_species_filters_catches_and_adds_affinity():
    s = [spot(1, "Oyster reefs & scattered shell"), spot(2, "Sand & mud flats", lat=28.61)]
    c = [catch(28.6, -95.9), catch(28.6, -95.9, species="Flounder", days_ago=9),
         catch(28.6, -95.9, species="Snook")]
    both = ["Redfish / Red Drum", "Flounder"]
    recs, _ = today.recommended_spots(s, c, NOW, species=both,
                                      profiles={n: SPECIES_DB[n] for n in both})
    top = next(r for r in recs if r["name"] == "Spot 1")
    assert top["n_near"] == 2                         # snook catch excluded
    assert any("favored structure for" in w for w in top["why"])
    assert top["past"] and "Shrimp" in top["past"][0]


def test_no_species_selected_uses_all_catches():
    recs, _ = today.recommended_spots([spot(1, "Tidal passes & cuts")], [catch(28.6, -95.9)], NOW)
    assert recs and recs[0]["n_near"] == 1


def test_empty_everything_still_builds_report():
    rep = _report([], [])
    assert rep["species"] and rep["spots"] == []
    assert any("No catches logged" in c for c in rep["caveats"])
    assert any("No saved or imported spots" in c for c in rep["caveats"])
    assert daily.to_markdown(rep) and daily.to_html(rep)


def test_database_error_is_reported_not_raised():
    rep = _report([], [], err="Saved spots and catches could not be loaded (boom).")
    assert any("could not be loaded" in c for c in rep["caveats"])


def test_report_contents():
    s = [spot(1, "Jetty", notes="[Imported from a.csv]"), spot(2, "Tidal passes & cuts", lat=28.61)]
    rep = _report(s, [catch(28.6, -95.9)])
    assert rep["species"] == sorted(rep["species"], key=lambda x: x["ease"], reverse=True)
    assert all(x["tackle"]["bait_lure"] and x["why"] for x in rep["species"])
    sp = rep["spots"][0]
    assert sp["coords"] and "°" in sp["dm"] and sp["source"] in ("imported", "marked")
    assert 1 <= len(rep["structures"]) <= 6
    assert all(x["why"] for x in rep["structures"])
    assert any(x["saved"] for x in rep["structures"])  # jetty / pass are saved types


def test_exports_are_escaped_and_complete():
    rep = _report([spot(1, "Jetty")], [])
    rep["spots"][0]["name"] = "<script>alert(1)</script>"
    md, page = daily.to_markdown(rep), daily.to_html(rep)
    assert "## 1. Easiest species today" in md and "## 3. Structure to look for today" in md
    assert "<script>" not in page and "&lt;script&gt;" in page
    assert "@media print" in page and page.startswith("<!doctype html>")


@pytest.mark.parametrize("lat,lon,expect", [(28.6689, -95.9431, "28°40.134'N 95°56.586'W"),
                                            (-33.5, 151.25, "33°30.000'S 151°15.000'E")])
def test_degree_minutes(lat, lon, expect):
    assert daily._dm(lat, lon) == expect


def test_ties_favor_selected_species_and_headline_names_them():
    rep = _report([], [], selected=("Flounder",))
    tied = [s for s in rep["species"] if s["ease"] == rep["species"][0]["ease"]]
    if any(s["name"] == "Flounder" for s in tied):
        assert tied[0]["name"] == "Flounder"
    assert rep["headline"].startswith("Best of your picks: Flounder")
