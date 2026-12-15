# Fishing Intelligence (prototype)

A Streamlit app that scores current fishing conditions and learns good spots from the catches
you log. It is a **decision aid built on model data and simple heuristics**, not a fish finder.
The map is a normal street/satellite map: no heat map and no generated search zones. Pins are
your catches; circles are spots learned from them.

## Run

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py
```

Tested with Python 3.12, Streamlit 1.68, folium 1.0.0, streamlit-folium 0.28.1,
streamlit-js-eval 1.0.0. The app uses `st.dataframe(width="stretch")` and
`st.context.timezone`, so keep Streamlit reasonably current.

## Layout

| Path | Responsibility |
|---|---|
| `app.py` | Streamlit UI only: sidebar, panels, forecast view, data-quality table |
| `fishing/constants.py` | Default location, API URLs, option lists |
| `fishing/models.py` | `SpeciesProfile`, `Reading` (value + provenance) |
| `fishing/species.py` | `SPECIES_DB` |
| `fishing/net.py` | HTTP helpers. Cached on success, **never cached on failure** |
| `fishing/weather.py` | Open-Meteo current conditions, hourly trends, trend notes, hourly forecast rows |
| `fishing/noaa.py` | NOAA CO-OPS tide predictions (stage at any time) and water temperature, NDBC buoys |
| `fishing/astro.py` | Sun position, light windows, moon phase (computed locally) |
| `fishing/zones.py` | Saltwater check, species-to-water-type compatibility |
| `fishing/scoring.py` | Feeding score and label, tackle advice, per-species summary (its grid/heat-point helpers are no longer used by the app) |
| `fishing/forecast.py` | Forecast logic (no UI): hourly feeding scores, 3/6/12 h summaries, best times |
| `fishing/formatting.py`, `mapview.py` | Display helpers and the folium map (catch pins + learned-spot circles) |
| `fishing/catch_ui.py` | Catch log and catch history sections of the main page (log from photo, edit, delete, backup) |
| `fishing/catchlog.py` | SQLite storage (`data/catches.db`, photos in `data/photos/`), CSV backup/restore |
| `fishing/history_weather.py` | Conditions snapshot for any place and time (same function for logging and for "now") |
| `fishing/learn.py` | Condition similarity and spot scoring from your logged catches |
| `fishing/photo.py` | EXIF location/time, image cleanup, optional species suggestion |
| `fishing/migrate_csv.py` | One-off import of the old `data/catches.csv` |
| `tests/` | pytest suite (see below) |

## Principles the code follows

- **Missing data is `Unavailable`**, never replaced by a default, and left out of scoring.
- **Every value has provenance**: type (`measured`, `modeled`, `forecast`, `computed`,
  `user-entered`, `estimated`), provider, time, and the station or grid cell it came from.
  The "Data quality" expander shows all of it.
- **Failures are not cached.** A failed request is retried on the next run.
- **Context is not score.** Front, rain and pressure notes are shown but do not change scores
  (no evidence yet for how they should).
- Confidence reflects data availability and is capped at 60% until real habitat data exists.

## Forecast view

The "Forecast" section at the bottom of the page covers the next 3, 6 and 12 hours (one tab
each). It adds no new data source: it reuses the hourly Open-Meteo series, the NOAA tide
predictions and the computed sun position that the rest of the page already uses.

- **One scoring rule.** Every forecast hour is scored by `scoring.feeding_score`, the same
  function behind the current "Feeding" figure, and labeled by `scoring.feeding_label`. The
  High / Moderate / Low bands live only there.
- **Same hours as the outlook table.** A window of *k* hours is the *k* hours after the
  current one, exactly the hours the "Weather trends and outlook" table summarizes.
- **Best times** are the hours scoring within `NEAR_PEAK` (3) points of the window's peak,
  merged into ranges. If that is every hour, the view says nothing stands out rather than
  naming a winner. Hours with thunderstorms in the model forecast are never recommended.
- **Manual tide/light describe right now only.** Forecast hours use NOAA tide predictions and
  the computed sun position instead. With no NOAA predictions (or in freshwater) tide is left
  out of the forecast scores; it is never guessed or projected forward.

## Catch log and learned spots

Everything is on the one page: open **Log a catch from a photo**, upload a photo and the location, time,
weather, tide and light are filled in; you add the bait or lure. Each catch stores the
conditions snapshot taken for its place and time, so spot scoring never re-fetches history.

- **Species suggestion** is optional: set `ANTHROPIC_API_KEY` (and optionally
  `CATCH_ID_MODEL`). The photo is sent to the Anthropic API with its EXIF/GPS stripped, and the
  suggestion always needs your confirmation. Without a key you pick the species by hand.
- **A catch cannot be saved while the weather lookup is failing.** Failed lookups are never
  cached (they go through `fishing.net`), and blank fields are stored as blank, not guessed.
- **Spot score** = how many of your past catches at a spot happened in conditions like right
  now (older catches count a little less). It only sees what you logged, so places you fish
  often look better and unfished places are invisible. Treat low-count spots as hints.
- **Your area is the location set in the sidebar** (place name, GPS or coordinates). There is no
  radius setting: catches within about 50 NM of it are used for learned spots and for framing
  the map. Catches farther away still show as pins.
- **Backups:** `data/` is local to wherever the app runs and is lost on many hosts when the
  app restarts. Use *Catch history > Backup and restore* (CSV, no photos) now and then.
- **Moving over the old CSV log:**
  `python -m fishing.migrate_csv data/catches.csv --tz America/Chicago [--backfill]`
  (`--tz` is the zone the old times were typed in; the existing database is copied to `.bak` first).
- `FISHING_DB` changes the database path (photos go next to it).

## Several target species

The sidebar's **Target species** is a multi-select. With more than one species, the right-hand
panel and the forecast get one tab per species (each has its own feeding score, tackle advice
and best learned spot), while the map and the learned-spots table combine all selected species.
The catch form's species defaults to the first one you picked.

## When a data service is slow or down

Requests to Open-Meteo and NOAA are retried up to 3 times for timeouts, dropped connections,
rate limits (HTTP 429) and server errors (5xx). If a refresh still fails, the page shows the
last good copy of that data (if under 3 hours old) with a note saying how old it is, plus a
"Retry data requests" button. Nothing is ever replaced by a made-up default. Conditions saved
with a catch never use old data: if the weather lookup fails, the Save button stays disabled.

## Tests

```bash
pip install -r requirements-dev.txt
pytest                      # ~265 tests, a few seconds, no network needed
```

- `test_golden.py` compares ~900 scenarios to `tests/golden.json`, a snapshot captured from the
  original single-file app. If you change scoring **on purpose**, review the diff and run
  `python -m tests.regen_golden`.
- `test_astro.py` checks sunrise, sunset, twilight, solar elevation and moon phase against the
  independent `astral` library.
- `test_app.py` runs the real `app.py` headlessly against `tests/fakes.py` (a fake network with
  outage, partial-failure and weather scenarios).

## Extending

- **New species**: add a `SpeciesProfile` to `fishing/species.py` (the `category` must be one of
  the keys in `ZONE_COMPAT`). `tests/test_scoring.py::test_species_database_is_well_formed`
  validates the shape.
- **New data source**: add a module that returns `Reading` objects and errors, call it through
  `fishing.net` so caching and failure behavior stay consistent, and add a scenario to
  `tests/fakes.py`.
- **Scoring change**: edit `fishing/scoring.py`, run `pytest`, inspect golden failures, then
  regenerate the snapshot deliberately.

## Known limitations

- There is no bathymetry or habitat data; spots come only from your own catches.
- Tide *stage* comes from predicted water level; current in passes can turn later.
- Forecast scores are the same uncalibrated heuristic applied hour by hour. They rank
  conditions within a window; they are not catch odds, and 12 h of model weather is less
  certain than the next 3.
- Weather and sea values are model output (Open-Meteo), not on-site sensors.
- Scores are additive heuristics, not calibrated against catch data.
- NOAA endpoints and the Open-Meteo marine variables were checked against documentation and a
  fake network, not against the live services from the development sandbox.
