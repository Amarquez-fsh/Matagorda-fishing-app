"""Data classes: species profiles and provenance-tracked readings."""
from __future__ import annotations

from dataclasses import dataclass





@dataclass
class SpeciesProfile:
    common_name: str
    scientific_name: str
    category: str  # "Inshore", "Nearshore", "Offshore / Pelagic", "Freshwater"
    preferred_temp_f: tuple[float, float]
    typical_depth_ft: tuple[float, float]
    structures: list[str]
    forage: list[str]
    lure_clear: dict[str, str]
    lure_stained: dict[str, str]
    favor_incoming_tide: bool


@dataclass
class Reading:
    label: str
    value: float | None
    unit: str
    kind: str  # modeled | measured | forecast | estimated | user-entered | computed | unavailable
    provider: str
    timestamp: str | None = None  # observation/model time, UTC
    grid_lat: float | None = None  # coordinates of the model grid cell actually used
    grid_lon: float | None = None
    note: str = ""
    distance_nm: float | None = None  # distance to the station, for station-based data
