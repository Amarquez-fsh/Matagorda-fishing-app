"""End-to-end UI tests. The real app.py runs headlessly against a fake network."""
from __future__ import annotations

import re

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from fishing.species import SPECIES_DB

COAST = (28.6689, -95.9431)
LUBBOCK = (33.5779, -101.8552)


def run_app(app_path, fake_net, *, loc=COAST, setup=None, fresh_cache=True, **scenario):
    if fresh_cache:
        st.cache_data.clear()
    net = fake_net(now=None, **scenario)           # now=None -> real clock, like the app
    at = AppTest.from_file(app_path, default_timeout=90)
    at.session_state["lat"], at.session_state["lon"] = loc
    at.run()
    if setup:
        net.calls.clear()          # only count requests made by the run AFTER the setup change
        setup(at)
        at.run()
    at.net = net
    return at


def metrics(at):
    return {m.label: m.value for m in at.metric}


def quality_rows(at, label):
    for d in at.dataframe:
        if "Variable" in d.value.columns:
            return d.value[d.value["Variable"] == label].to_dict("records")
    return []


def texts(at):
    return [m.value for m in at.markdown]


def test_happy_path_renders_everything(app_path, fake_net):
    at = run_app(app_path, fake_net)
    assert not at.exception
    m = metrics(at)
    for label in ("Tide stage", "Light window", "Sun angle", "Pressure trend", "Habitat fit",
                  "Feeding", "Confidence", "Water temp (buoy)", "Water temp (tide station)"):
        assert label in m, label
    assert m["Water temp (buoy)"] == "74 °F"
    assert not at.warning


def test_measured_water_temperature_is_preferred_and_labeled(app_path, fake_net):
    at = run_app(app_path, fake_net)
    used = quality_rows(at, "Water temperature used in scoring")[0]
    assert used["Type"] == "measured" and "Buoy 42019" in used["Note"]
    assert quality_rows(at, "Tide stage")[0]["Type"] == "forecast"
    assert quality_rows(at, "Light window")[0]["Type"] == "computed"


@pytest.mark.parametrize("species", [n for n, p in SPECIES_DB.items() if p.category != "Freshwater"])
def test_every_saltwater_species_renders(app_path, fake_net, species):
    at = run_app(app_path, fake_net, setup=lambda a: a.sidebar.multiselect(key="species_Saltwater Mode").set_value([species]))
    assert not at.exception and "Confidence" in metrics(at)


def test_freshwater_mode_has_no_tide_or_noaa(app_path, fake_net):
    at = run_app(app_path, fake_net, loc=LUBBOCK,
                 setup=lambda a: a.sidebar.radio(key="mode").set_value("Freshwater Mode"))
    assert not at.exception
    m = metrics(at)
    assert "Tide stage" not in m and "Water temp (buoy)" not in m
    assert "Light window" in m and "Pressure trend" in m
    assert not any("tidesandcurrents" in u or "ndbc" in u for u in at.net.calls)
    assert not any("tide" in t.lower() for t in texts(at) if t.startswith("- "))
    used = quality_rows(at, "Water temperature used in scoring")[0]
    assert used["Type"] == "estimated"            # air-temperature proxy, labeled as such


def test_weather_outage_shows_unavailable_not_defaults_and_recovers(app_path, fake_net):
    at = run_app(app_path, fake_net, weather="down")
    assert not at.exception
    m = metrics(at)
    assert m["Air temp"] == "Unavailable" and m["Wind"] == "Unavailable"
    assert any("weather" in w.value for w in at.warning)
    assert "Confidence" in m                                   # still produces a (low-data) answer
    at2 = run_app(app_path, fake_net, fresh_cache=False)       # service is back: nothing stuck in cache
    assert metrics(at2)["Air temp"] == "68 °F"


def test_tide_outage_falls_back_to_manual_inputs(app_path, fake_net):
    at = run_app(app_path, fake_net, tides="down")
    assert not at.exception
    assert any("manual tide" in w.value for w in at.warning)
    assert quality_rows(at, "Tide stage")[0]["Type"] == "user-entered"


def test_manual_tide_and_light_override_noaa_and_sun(app_path, fake_net):
    def setup(a):
        a.sidebar.radio(key="tide_input").set_value("Manual")
        a.sidebar.selectbox(key="tide_state").select("Outgoing")
        a.sidebar.radio(key="light_input").set_value("Manual")
        a.sidebar.selectbox(key="light").select("Dusk / Civil Twilight")
    at = run_app(app_path, fake_net, setup=setup)
    assert not at.exception
    assert quality_rows(at, "Tide stage")[0]["Unit / text"] == "Outgoing"
    assert metrics(at)["Light window"] == "Dusk / Civil Twilight"
    assert quality_rows(at, "Light window")[0]["Type"] == "user-entered"


def test_inland_point_is_blocked_then_override_proceeds(app_path, fake_net):
    at = run_app(app_path, fake_net, loc=LUBBOCK, marine="land")
    assert not at.exception and "Confidence" not in metrics(at)
    assert any("No marine model data" in w.value for w in at.warning)
    at = run_app(app_path, fake_net, loc=LUBBOCK, marine="land",
                 setup=lambda a: a.sidebar.checkbox(key="force_salt").set_value(True))
    assert not at.exception and "Confidence" in metrics(at)


def test_wrong_water_type_warns(app_path, fake_net):
    def setup(a):
        a.sidebar.multiselect(key="species_Saltwater Mode").set_value(["Red Snapper"])
        a.sidebar.selectbox(key="zone").select("Bay / Inshore")
    at = run_app(app_path, fake_net, setup=setup)
    assert any("poor match" in w.value for w in at.warning)


def test_trend_data_outage_degrades_gracefully(app_path, fake_net):
    at = run_app(app_path, fake_net, hourly="down")
    assert not at.exception and "Confidence" in metrics(at)
    assert any("Hourly trend data unavailable" in i.value for i in at.info)
    assert "Pressure trend" not in metrics(at)


def test_front_and_rain_notes_are_shown_but_labeled_unscored(app_path, fake_net):
    at = run_app(app_path, fake_net, hourly="front")
    t = texts(at)
    assert any("cold front" in x for x in t) and any("not part of the score" in x for x in t)
    at = run_app(app_path, fake_net, hourly="rain")
    assert any("Heavy recent rain" in x for x in texts(at))


def test_no_invented_defaults_when_everything_is_down(app_path, fake_net):
    at = run_app(app_path, fake_net, weather="down", tides="down", ndbc="down", marine="sst400",
                 hourly="down")
    assert not at.exception
    m = metrics(at)
    assert m["Air temp"] == "Unavailable" and m["Wind"] == "Unavailable"
    used = quality_rows(at, "Water temperature used in scoring")[0]
    assert used["Type"] in ("unavailable", "estimated", "modeled")
    assert used["Type"] != "measured"


# ---- forecast view (next 3 / 6 / 12 hours) ------------------------------------------------
def forecast_tables(at):
    return [d.value for d in at.dataframe if "Feeding (%)" in d.value.columns]


def test_forecast_shows_3_6_and_12_hour_windows(app_path, fake_net):
    at = run_app(app_path, fake_net)
    assert not at.exception and not at.warning
    m = metrics(at)
    for k in (3, 6, 12):
        assert re.fullmatch(r"\d+% \((High|Moderate|Low)\)", m[f"Avg feeding (next {k} h)"])
        assert f"Peak feeding (next {k} h)" in m and f"Rain (next {k} h)" in m
    # the fake hourly feed ramps wind +1 mph per hour with steady 15 mph gusts
    assert m["Max wind / gust (next 3 h)"] == "13 / 15 mph"
    assert m["Max wind / gust (next 12 h)"] == "22 / 15 mph"
    tables = forecast_tables(at)
    assert sorted(len(t) for t in tables) == [3, 6, 12]
    assert all("Tide" in t.columns for t in tables)


def test_forecast_lists_best_times_with_reasons(app_path, fake_net):
    at = run_app(app_path, fake_net)
    t = texts(at)
    assert "**Best times**" in t
    assert any(x.startswith("- **") and "feeding" in x and "%" in x for x in t)


def test_forecast_never_recommends_thunderstorm_hours(app_path, fake_net):
    at = run_app(app_path, fake_net, hourly="thunder")
    assert not at.exception
    assert any("Thunderstorms are in the model forecast" in w.value for w in at.warning)
    assert "- No hour in this window can be recommended." in texts(at)


def test_forecast_without_tide_predictions_leaves_tide_out(app_path, fake_net):
    at = run_app(app_path, fake_net, tides="down")
    assert not at.exception
    assert any("Tide is left out of the forecast scores" in i.value for i in at.info)
    assert all(set(t["Tide"]) == {"n/a"} for t in forecast_tables(at))


def test_forecast_uses_noaa_hourly_tide_even_with_manual_tide_selected(app_path, fake_net):
    def setup(a):
        a.sidebar.radio(key="tide_input").set_value("Manual")
        a.sidebar.selectbox(key="tide_state").select("Slack")
    at = run_app(app_path, fake_net, setup=setup)
    assert not at.exception
    states = {s for t in forecast_tables(at) for s in t["Tide"]}
    assert states <= {"Incoming", "Outgoing", "Slack"} and len(states) >= 2


def test_forecast_in_freshwater_has_no_tide_column(app_path, fake_net):
    at = run_app(app_path, fake_net, loc=LUBBOCK,
                 setup=lambda a: a.sidebar.radio(key="mode").set_value("Freshwater Mode"))
    assert not at.exception
    tables = forecast_tables(at)
    assert sorted(len(t) for t in tables) == [3, 6, 12]
    assert all("Tide" not in t.columns for t in tables)


def test_forecast_is_skipped_when_hourly_data_is_down(app_path, fake_net):
    at = run_app(app_path, fake_net, hourly="down")
    assert not at.exception
    assert any("Hourly forecast data unavailable" in i.value for i in at.info)
    assert "Avg feeding (next 3 h)" not in metrics(at) and not forecast_tables(at)
