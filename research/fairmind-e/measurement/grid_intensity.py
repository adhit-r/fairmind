"""Bundled grid carbon-intensity data for the FairMind-E measurement harness.

Two datasets:

- ``GRID_INTENSITY_G_PER_KWH``: annual-average intensity of electricity
  generation per country (gCO2e/kWh), from Ember's Yearly Electricity Data
  (see ``DATA_SOURCE_NOTE`` for the edition). Used by the manual_flop method
  and the region_shift mitigation. Ember's figure covers lifecycle emissions
  of generation; it is a national average, not a marginal or hourly factor.
- ``HOURLY_SHAPE_MULTIPLIERS``: a generic 24-value diurnal shape (solar dip
  around midday, evening peak) applied to a region's base intensity. Used by
  the time_shift mitigation. PLACEHOLDER: the shape is illustrative, not
  measured, and results derived from it are not citable.

Rows derived from this module always carry ``provenance_class=manual``.
Result files recorded before 2026-12-09 used an earlier development table
(India 713.0); their ``intensity_source`` column says so.
"""

from __future__ import annotations

DATA_SOURCE_YEAR = 2025
DATA_SOURCE_NOTE = (
    "Ember, Yearly Electricity Data, emissions intensity of total generation, "
    "data year 2025, file release_generation_yearly_global.csv as published "
    "2026-12-01 (https://ember-energy.org/data/yearly-electricity-data/)"
)

# Country ISO-3166 alpha-3 code -> annual-average intensity in gCO2e/kWh.
# "market" equals "location": the harness claims no contractual instruments,
# and without them or a residual mix the GHG Protocol Scope 2 Guidance falls
# back to the grid average for the market-based figure.
GRID_INTENSITY_G_PER_KWH: dict[str, dict[str, float]] = {
    "IND": {"location": 665.68, "market": 665.68},
    "USA": {"location": 384.40, "market": 384.40},
    "DEU": {"location": 334.12, "market": 334.12},
    "FRA": {"location": 41.22, "market": 41.22},
    "SWE": {"location": 35.58, "market": 35.58},
}

DEFAULT_REGION = "IND"

# Generic diurnal shape: multiplier on the region's base location intensity,
# indexed by local hour 0-23. Mean is close to 1.0; midday solar depresses
# intensity, the evening ramp raises it. PLACEHOLDER shape, not measured.
HOURLY_SHAPE_MULTIPLIERS: tuple[float, ...] = (
    1.04, 1.02, 1.00, 0.99, 0.98, 0.99,  # 00-05
    1.01, 1.03, 1.02, 0.97, 0.90, 0.84,  # 06-11
    0.80, 0.78, 0.80, 0.85, 0.92, 1.02,  # 12-17
    1.12, 1.18, 1.16, 1.12, 1.09, 1.06,  # 18-23
)


def intensities_for(region: str) -> dict[str, float]:
    """Return {"location": ..., "market": ...} for a region code.

    Raises KeyError for unknown regions; callers surface the known set in the
    error path rather than guessing a value.
    """

    if region not in GRID_INTENSITY_G_PER_KWH:
        known = ", ".join(sorted(GRID_INTENSITY_G_PER_KWH))
        raise KeyError(f"region {region!r} not in bundled table ({known})")
    return dict(GRID_INTENSITY_G_PER_KWH[region])


def hourly_location_intensity(region: str, hour: int) -> float:
    """Location intensity for a region at a local hour, via the bundled shape."""

    if not 0 <= hour <= 23:
        raise ValueError(f"hour must be 0..23, got {hour}")
    base = intensities_for(region)["location"]
    return base * HOURLY_SHAPE_MULTIPLIERS[hour]
