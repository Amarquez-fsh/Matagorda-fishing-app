"""Shared constants: default location, API endpoints, and UI option lists."""
from __future__ import annotations






DEFAULT_LAT = 28.6689


DEFAULT_LON = -95.9431


WEATHER_URL = "https://api.open-meteo.com/v1/forecast"


MARINE_URL = "https://marine-api.open-meteo.com/v1/marine"


WEATHER_PROVIDER = "Open-Meteo weather model"


MARINE_PROVIDER = "Open-Meteo Marine model"


LIGHT_WINDOWS = [
    "Dawn / Civil Twilight",
    "Morning",
    "Midday",
    "Afternoon",
    "Dusk / Civil Twilight",
    "Night",
]


TIDE_CYCLES = ["Spring Tide", "Neap Tide", "Transitional"]


MOON_PHASES = [
    "New Moon",
    "Waxing Crescent",
    "First Quarter",
    "Waxing Gibbous",
    "Full Moon",
    "Waning Gibbous",
    "Last Quarter",
    "Waning Crescent",
]
