"""Catch log, learning, photo and conditions-snapshot tests (no network needed)."""
from __future__ import annotations

import io
import warnings
from datetime import datetime, timedelta, timezone

import pytest
import requests
import streamlit as st
from PIL import Image
from streamlit.testing.v1 import AppTest

from fishing import catchlog, history_weather, learn, photo
from fishing.catch_ui import water_type_of
from tests.fakes import FakeNetwork, Resp

UTC = timezone.utc
COAST = (28.6689, -95.9431)


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(catchlog, "DB_PATH", tmp_path / "c.db")
    monkeypatch.setattr(catchlog, "PHOTO_DIR", tmp_path / "photos")
    return tmp_path


def add(when=None, lat=28.7, lon=-95.9, species="Red Drum", cond=None, **kw):
    return catchlog.add_catch(
        caught_at=when or datetime.now(UTC), lat=lat, lon=lon, species=species,
        water_type="Saltwater", bait_type=kw.get("bait_type", "Soft plastic"),
        bait_name=kw.get("bait_name", "paddle tail"), color=kw.get("color", "chartreuse"),
        length_in=None, notes="", conditions=cond or {}, sources={}, jpeg=kw.get("jpeg"))


GOOD = {"water_temp_f": 72.0, "air_temp_f": 75.0, "wind_mph": 10.0, "wind_dir_deg": 90.0,
        "pressure_d3": 0.0, "cloud_pct": 40.0, "tide_state": "Incoming",
        "tide_cycle": "Spring Tide", "light_window": "Morning"}


# ---------------- learn ----------------
def test_identical_conditions_score_one():
    s, _ = learn.similarity(GOOD, GOOD)
    assert s == pytest.approx(1.0)


def test_too_little_evidence_scores_zero():
    s, _ = learn.similarity({"air_temp_f": 70.0}, {"air_temp_f": 70.0})
    assert s == 0.0


def test_wind_direction_is_circular_and_ignored_in_calm():
    a = {**GOOD, "wind_dir_deg": 359.0}
    near = learn.similarity(a, {**GOOD, "wind_dir_deg": 1.0})[0]
    far = learn.similarity(a, {**GOOD, "wind_dir_deg": 180.0})[0]
    assert near > 0.95 > far
    calm_a, calm_b = {**GOOD, "wind_mph": 1.0}, {**GOOD, "wind_mph": 1.0, "wind_dir_deg": 270.0}
    assert "wind_dir_deg" not in learn.similarity(calm_a, calm_b)[1]


def test_recommend_prefers_spot_with_matching_conditions():
    now = datetime.now(UTC)
    cold = {**GOOD, "water_temp_f": 52.0, "air_temp_f": 45.0, "tide_state": "Outgoing"}
    catches = [
        {"species": "Red Drum", "lat": 28.70, "lon": -95.90, "caught_at": "a", "caught_dt": now - timedelta(days=30),
         "conditions": GOOD, "bait_name": "paddle tail", "color": "chartreuse", "bait_type": "x"},
        {"species": "Red Drum", "lat": 28.90, "lon": -95.50, "caught_at": "b", "caught_dt": now - timedelta(days=30),
         "conditions": cold, "bait_name": "spoon", "color": "gold", "bait_type": "x"},
    ]
    recs = learn.recommend(catches, GOOD)
    assert len(recs) == 2
    assert recs[0]["lat"] == pytest.approx(28.70) and recs[0]["score"] > recs[1]["score"]
    assert recs[0]["top_baits"][0][0].startswith("paddle tail")


def test_recommend_clusters_nearby_catches_and_filters():
    now = datetime.now(UTC)
    mk = lambda lat, sp: {"species": sp, "lat": lat, "lon": -95.9, "caught_at": str(lat),
                          "caught_dt": now, "conditions": GOOD, "bait_name": "", "color": "",
                          "bait_type": ""}
    catches = [mk(28.7000, "Red Drum"), mk(28.7010, "Red Drum"), mk(29.5, "Flounder")]
    assert len(learn.recommend(catches, GOOD)) == 2
    assert len(learn.recommend(catches, GOOD, species="Flounder")) == 1
    assert len(learn.recommend(catches, GOOD, center=(28.7, -95.9), max_dist_nm=10)) == 1


# ---------------- catchlog ----------------
def test_add_list_update_delete_roundtrip(db):
    cid = add(cond=GOOD, jpeg=b"\xff\xd8fake")
    c = catchlog.list_catches()[0]
    assert c["id"] == cid and c["conditions"]["tide_state"] == "Incoming"
    assert (db / "photos" / f"{cid}.jpg").exists()
    catchlog.update_catch(cid, color="gold", length_in=21.5)
    c = catchlog.list_catches()[0]
    assert c["color"] == "gold" and c["length_in"] == 21.5 and c["lat"] == 28.7
    with pytest.raises(ValueError):
        catchlog.update_catch(cid, lat=1.0)          # location is not editable
    catchlog.delete_catch(cid)
    assert catchlog.list_catches() == [] and not (db / "photos" / f"{cid}.jpg").exists()


def test_delete_never_removes_files_outside_photo_dir(db, tmp_path):
    victim = tmp_path / "precious.txt"
    victim.write_text("keep")
    cid = add()
    with catchlog._conn() as c:
        c.execute("UPDATE catches SET photo_path=? WHERE id=?", (str(victim), cid))
    catchlog.delete_catch(cid)
    assert victim.exists()


def test_connections_are_closed(db):
    with warnings.catch_warnings():
        warnings.simplefilter("error", ResourceWarning)
        for _ in range(30):
            catchlog.list_catches()
        import gc
        gc.collect()


def test_export_import_roundtrip_skips_duplicates_and_bad_rows(db):
    add(cond=GOOD)
    backup = catchlog.export_csv()
    assert catchlog.import_csv(backup) == (0, 1)       # same catch again is a duplicate
    bad = backup + b"not-a-date,999,0,Red Drum,,,,,,,{},{}\n"
    assert catchlog.import_csv(bad) == (0, 2)
    other = io.StringIO()
    other.write(backup.decode().replace("28.7", "29.1"))
    assert catchlog.import_csv(other.getvalue().encode()) == (1, 0)
    assert len(catchlog.list_catches()) == 2


# ---------------- photo ----------------
def _jpeg_with_exif(lat=28.5, lon=-95.5, when="2026:12:05 14:30:00", offset="-06:00"):
    img = Image.new("RGB", (40, 30), "blue")
    ex = Image.Exif()
    ex[306] = when
    sub = ex.get_ifd(0x8769)
    sub[36867], sub[36880] = when, offset
    gps = ex.get_ifd(0x8825)
    gps[1], gps[2] = "N", (28.0, 30.0, 0.0)
    gps[3], gps[4] = "W", (95.0, 30.0, 0.0)
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=ex)
    return buf.getvalue()


def test_read_exif_location_and_time_with_offset():
    r = photo.read_exif(_jpeg_with_exif())
    assert r["lat"] == pytest.approx(28.5) and r["lon"] == pytest.approx(-95.5)
    assert r["taken_utc"] == datetime(2026, 12, 5, 20, 30, tzinfo=UTC)


def test_read_exif_without_metadata_is_all_none():
    buf = io.BytesIO()
    Image.new("RGB", (10, 10)).save(buf, "PNG")
    r = photo.read_exif(buf.getvalue())
    assert r["lat"] is None and r["taken_utc"] is None and r["taken_naive_local"] is None
    assert photo.read_exif(b"garbage")["lat"] is None


def test_stored_photo_has_no_gps():
    out = photo.prepare_image(_jpeg_with_exif())
    assert photo.read_exif(out)["lat"] is None


def test_identify_fish_needs_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert photo.identify_fish(b"x", ["Red Drum"]) is None


def test_identify_fish_maps_unknown_species_to_other(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    body = {"content": [{"type": "text", "text": 'ok {"species":"Mystery","confidence":0.4} '}]}
    monkeypatch.setattr(requests, "post", lambda *a, **k: Resp(200, body))
    assert photo.identify_fish(b"x", ["Red Drum"])["species"] == "Other"
    monkeypatch.setattr(requests, "post", lambda *a, **k: Resp(500, {}))
    assert "error" in photo.identify_fish(b"x", ["Red Drum"])


# ---------------- history_weather ----------------
class HistFake(FakeNetwork):
    """FakeNetwork plus the start/end-date hourly requests the snapshot makes."""
    fail_weather = 0

    def __call__(self, url, params=None, timeout=None):
        p = params or {}
        if "geocoding" in url:
            self.calls.append(url)
            return Resp(200, {"results": [{"name": "Port Aransas", "admin1": "Texas",
                                           "latitude": 27.8339, "longitude": -97.0611}]})
        if "hourly" in p and "start_date" in p:
            self.calls.append(url)
            if "marine" in url:
                cols = {"sea_surface_temperature": 24.0, "wave_height": 0.5}
            else:
                if self.fail_weather > 0:
                    self.fail_weather -= 1
                    raise requests.ConnectionError("down")
                cols = {"temperature_2m": 70.0, "wind_speed_10m": 12.0, "wind_direction_10m": 90.0,
                        "wind_gusts_10m": 18.0, "cloud_cover": 30.0, "precipitation": 0.0,
                        "pressure_msl": 1015.0}
            d0 = datetime.fromisoformat(p["start_date"]).replace(tzinfo=UTC)
            n = ((datetime.fromisoformat(p["end_date"]) - datetime.fromisoformat(p["start_date"])).days + 1) * 24
            times = [(d0 + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(n)]
            return Resp(200, {"hourly": {"time": times, **{k: [v] * n for k, v in cols.items()}}})
        return super().__call__(url, params, timeout)


@pytest.fixture
def hist(monkeypatch):
    fake = HistFake(now=None)
    monkeypatch.setattr(requests, "get", fake)
    return fake


def test_snapshot_saltwater_has_tide_and_sst(hist):
    s = history_weather.snapshot(*COAST, datetime.now(UTC), tide=True)
    f = s["features"]
    assert s["errors"] == []
    assert f["tide_state"] in ("Incoming", "Outgoing", "Slack")
    assert f["sst_f"] == pytest.approx(75.2)
    assert f["water_temp_f"] == pytest.approx(71.6)          # NOAA measured beats the model
    assert s["sources"]["water_temp"] == "NOAA measured"
    assert f["pressure_d3"] == 0 and f["moon_phase"] and f["light_window"]


def test_snapshot_freshwater_skips_marine_and_tide(hist):
    s = history_weather.snapshot(33.58, -101.86, datetime.now(UTC), tide=False)
    assert s["features"]["tide_state"] is None and s["features"]["sst_f"] is None
    assert not any("marine" in u or "tidesandcurrents" in u for u in hist.calls)


def test_snapshot_user_water_temp_wins(hist):
    s = history_weather.snapshot(*COAST, datetime.now(UTC), water_temp_f=61.0, tide=True)
    assert s["features"]["water_temp_f"] == 61.0 and s["sources"]["water_temp"] == "entered by you"


def test_snapshot_failure_is_reported_and_not_cached(hist):
    hist.fail_weather = 3                      # outlasts the 3 attempts
    bad = history_weather.snapshot(*COAST, datetime.now(UTC), tide=False)
    assert any(e.startswith("weather") for e in bad["errors"])
    assert bad["features"].get("air_temp_f") is None
    good = history_weather.snapshot(*COAST, datetime.now(UTC), tide=False)   # retried, not remembered
    assert good["errors"] == [] and good["features"]["air_temp_f"] == 70.0


def test_snapshot_old_catch_uses_archive(hist):
    history_weather.snapshot(*COAST, datetime.now(UTC) - timedelta(days=200), tide=False)
    assert any("archive-api" in u for u in hist.calls)


# ---------------- UI ----------------
def test_water_type_mapping():
    assert water_type_of("Spotted Seatrout") == "Saltwater"
    assert water_type_of("Largemouth Bass") == "Freshwater"
    assert water_type_of("Mystery") is None


def run_catch_page(hist, app_path):
    st.cache_data.clear()
    at = AppTest.from_file(app_path, default_timeout=90)
    at.session_state["lat"], at.session_state["lon"] = COAST
    at.session_state["last_loc"] = COAST
    at.run()
    return at


def test_log_a_catch_without_photo_saves_conditions_and_tide(db, hist, app_path):
    at = run_catch_page(hist, app_path)
    assert not at.exception
    next(b for b in at.button if b.label == "Log without a photo").click()
    at.run()
    assert not at.exception
    at.text_input(key="bn_manual").set_value("4in paddle tail")
    at.text_input(key="bc_manual").set_value("new penny")
    at.run()
    save = next(b for b in at.button if b.label == "Save catch")
    assert not save.disabled
    save.click()
    at.run()
    assert not at.exception
    rows = catchlog.list_catches()
    assert len(rows) == 1
    c = rows[0]
    assert c["water_type"] == "Saltwater" and c["bait_name"] == "4in paddle tail"
    assert c["conditions"]["tide_state"] in ("Incoming", "Outgoing", "Slack")   # the old bug left this blank
    assert any("Saved catch" in s.value for s in at.success)
    # the form starts fresh for the next catch
    assert "bn_manual" not in at.session_state


def test_save_is_blocked_when_weather_is_down(db, hist, app_path):
    hist.fail_weather = 99
    at = run_catch_page(hist, app_path)
    next(b for b in at.button if b.label == "Log without a photo").click()
    at.run()
    assert not at.exception
    assert next(b for b in at.button if b.label == "Save catch").disabled
    assert catchlog.list_catches() == []


def test_everything_is_on_one_page_with_no_radius(db, hist, app_path):
    add(cond=GOOD, lat=28.7, lon=-95.9, species="Spotted Seatrout")
    add(cond=GOOD, lat=28.9, lon=-95.5, species="Spotted Seatrout")
    at = run_catch_page(hist, app_path)
    assert not at.exception
    assert not any("radius" in (s.label or "").lower() for s in at.sidebar.slider)
    labels = [e.label for e in at.expander]
    assert any(l.startswith("Log a catch from a photo") for l in labels)
    assert any(l.startswith("Logged catch history (2 catches)") for l in labels)
    assert any("Best learned spot" in m.value for m in at.markdown)
    assert any("Learned spots for Spotted Seatrout" in h.value for h in at.subheader)
    assert len(at.dataframe) >= 1


def test_logging_on_the_main_page_updates_the_pins(db, hist, app_path):
    at = run_catch_page(hist, app_path)
    next(b for b in at.button if b.label == "Log without a photo").click()
    at.run()
    at.text_input(key="bn_manual").set_value("paddle tail")
    at.text_input(key="bc_manual").set_value("chartreuse")
    at.run()
    next(b for b in at.button if b.label == "Save catch").click()
    at.run()
    assert not at.exception
    assert any("Saved catch" in s.value for s in at.success)
    assert any("Pins are your 1 logged catch" in c.value for c in at.caption)


def test_place_search_moves_the_search_center(db, hist, app_path):
    st.cache_data.clear()
    at = AppTest.from_file(app_path, default_timeout=90)
    at.session_state["lat"], at.session_state["lon"] = COAST
    at.run()
    at.text_input(key="place_query").set_value("Port Aransas")
    next(b for b in at.button if b.label == "Set location").click()
    at.run()
    assert not at.exception
    assert at.session_state["lat"] == pytest.approx(27.8339)
    assert any("Port Aransas, Texas" in s.value for s in at.sidebar.success)


def test_migrate_old_csv(db, tmp_path):
    from fishing.migrate_csv import migrate
    csvp = tmp_path / "old.csv"
    csvp.write_text(
        "catch_id,timestamp,lat,lon,species,bait_type,bait_color,temp_f,wind_mph,wind_dir_deg,"
        "pressure_hpa,cloud_pct,notes,photo_path\n"
        "abc,2026-12-05 14:30,28.7,-95.9,Spotted Seatrout,Paddle tail,Chartreuse,70,12,135,1015,25,windy,\n"
        "def,garbage,28.7,-95.9,Flounder,Spoon,Gold,,,,,,,\n")
    assert migrate(csvp, "America/Chicago") == (1, 1)
    assert migrate(csvp, "America/Chicago") == (0, 2)           # safe to rerun
    c = catchlog.list_catches()[0]
    assert c["caught_at"].startswith("2026-12-05T20:30")        # 14:30 CST -> 20:30 UTC
    assert c["bait_name"] == "Paddle tail" and c["color"] == "Chartreuse"
    assert c["water_type"] == "Saltwater" and c["conditions"]["wind_mph"] == 12.0


def test_main_page_has_plain_map_and_learns_from_catches(db, hist, app_path):
    from fishing import mapview
    import inspect
    assert "HeatMap" not in inspect.getsource(mapview)
    st.cache_data.clear()

    def open_page():
        at = AppTest.from_file(app_path, default_timeout=90)
        at.session_state["lat"], at.session_state["lon"] = COAST
        at.run()
        assert not at.exception
        return at

    at = open_page()                                   # nothing logged yet
    assert not any("Learned spots for" in h.value for h in at.subheader)
    assert any("No Spotted Seatrout catches logged yet" in i.value for i in at.info)
    assert not any("Top 5 search zones" in h.value for h in at.subheader)

    add(cond=GOOD, lat=28.70, lon=-95.90, species="Spotted Seatrout", bait_name="paddle tail")
    at = open_page()                                   # one catch in the area
    assert any("Best learned spot" in m.value for m in at.markdown)
    assert any("Learned spots for Spotted Seatrout" in h.value for h in at.subheader)


def test_recommend_accepts_several_species():
    now = datetime.now(UTC)
    mk = lambda lat, sp: {"species": sp, "lat": lat, "lon": -95.9, "caught_at": sp + str(lat),
                          "caught_dt": now, "conditions": GOOD, "bait_name": "", "color": "",
                          "bait_type": ""}
    catches = [mk(28.7, "Spotted Seatrout"), mk(29.0, "Flounder"), mk(29.5, "Snook")]
    assert len(learn.recommend(catches, GOOD, species="Flounder")) == 1
    assert len(learn.recommend(catches, GOOD, species=["Flounder", "Snook"])) == 2
    assert len(learn.recommend(catches, GOOD, species={"Spotted Seatrout", "Flounder", "Snook"})) == 3
    assert len(learn.recommend(catches, GOOD)) == 3


def _page(hist, app_path, species):
    st.cache_data.clear()
    at = AppTest.from_file(app_path, default_timeout=90)
    at.session_state["lat"], at.session_state["lon"] = COAST
    at.run()
    at.sidebar.multiselect(key="species_Saltwater Mode").set_value(species)
    at.run()
    assert not at.exception
    return at


def test_several_target_species_get_their_own_tabs_and_shared_spots(db, hist, app_path):
    add(cond=GOOD, lat=28.70, lon=-95.90, species="Spotted Seatrout")
    add(cond=GOOD, lat=28.95, lon=-95.50, species="Flounder")
    at = _page(hist, app_path, ["Spotted Seatrout", "Flounder"])
    assert len(at.tabs) >= 4                    # 2 species panels + 2 forecast tabs (+ window tabs)
    heads = [h.value for h in at.subheader]
    assert "Spotted Seatrout" in heads and "Flounder" in heads
    assert any(h == "Learned spots for Spotted Seatrout, Flounder" for h in heads)
    assert len([m for m in at.markdown if "Best learned spot" in m.value]) == 2


def test_each_species_only_uses_its_own_catches(db, hist, app_path):
    add(cond=GOOD, lat=28.70, lon=-95.90, species="Spotted Seatrout")
    at = _page(hist, app_path, ["Spotted Seatrout", "Flounder"])
    assert len([m for m in at.markdown if "Best learned spot" in m.value]) == 1
    assert any("No Flounder catches logged yet" in i.value for i in at.info)


def test_empty_species_selection_falls_back_with_a_warning(db, hist, app_path):
    at = _page(hist, app_path, [])
    assert any("Pick at least one species" in w.value for w in at.sidebar.warning)
    assert "Spotted Seatrout" in [h.value for h in at.subheader]


def test_catch_form_defaults_to_the_first_target_species(db, hist, app_path):
    at = _page(hist, app_path, ["Flounder", "Snook"])
    next(b for b in at.button if b.label == "Log without a photo").click()
    at.run()
    assert at.selectbox(key="sp_manual").value == "Flounder"
