"""Offline catalog enrichment: raw specs to feature strengths.

The hardest judgment in a recommender is "is this phone good for X?". Doing it
once, offline, in plain code means every turn reads a precomputed number
instead of asking a model, and every number can be traced to a spec and a rule.
"""

from __future__ import annotations

from shopassist.models import PhoneSpecs
from shopassist.taxonomy import Feature


def _ramp(x: float, points: list[tuple[float, float]]) -> float:
    """Piecewise-linear interpolation through sorted (x, y) points, clamped."""
    if x <= points[0][0]:
        return points[0][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:], strict=False):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return points[-1][1]


def _clamp(x: float) -> float:
    return round(max(0.0, min(1.0, x)), 3)


def enrich(s: PhoneSpecs) -> dict[Feature, float]:
    f: dict[Feature, float] = {}
    f[Feature.RUGGED] = _clamp(
        _ramp(s.drop_rated_m, [(0, 0.1), (1.0, 0.45), (1.8, 0.85), (2.4, 1.0)])
        + (0.1 if s.ip_rating >= 8 else 0.0)
    )
    f[Feature.WATER_RESISTANT] = _clamp(_ramp(s.ip_rating, [(0, 0.0), (4, 0.25), (7, 0.75), (8, 1.0)]))
    f[Feature.PARENTAL_CONTROLS] = {0: 0.2, 1: 0.55, 2: 1.0}[s.parental_suite]
    f[Feature.LONG_BATTERY] = _clamp(
        _ramp(s.battery_mah, [(3300, 0.15), (4500, 0.5), (5000, 0.7), (5500, 0.85), (6000, 1.0)])
    )
    f[Feature.FAST_CHARGING] = _clamp(_ramp(s.charge_w, [(10, 0.0), (25, 0.45), (45, 0.8), (65, 1.0)]))
    f[Feature.WIRELESS_CHARGING] = 0.9 if s.wireless_charging else 0.0
    f[Feature.PRO_CAMERA] = _clamp((s.camera_sensor_class - 1) / 4 * 0.85 + (0.15 if s.main_camera_mp >= 48 else 0.0))
    f[Feature.ZOOM_CAMERA] = _clamp(_ramp(s.optical_zoom_x, [(1, 0.0), (2, 0.4), (3, 0.65), (5, 1.0)]))
    f[Feature.LOW_LIGHT_CAMERA] = _clamp(_ramp(s.camera_sensor_class, [(1, 0.1), (2, 0.35), (3, 0.6), (4, 0.85), (5, 1.0)]))
    f[Feature.LARGE_DISPLAY] = _clamp(_ramp(s.screen_in, [(5.8, 0.05), (6.3, 0.4), (6.6, 0.7), (6.8, 0.9), (7.5, 1.0)]))
    f[Feature.COMPACT] = _clamp(_ramp(s.screen_in, [(5.5, 1.0), (5.9, 0.9), (6.1, 0.7), (6.3, 0.4), (6.6, 0.1)]))
    f[Feature.HIGH_REFRESH_DISPLAY] = _clamp(_ramp(s.refresh_hz, [(60, 0.1), (90, 0.55), (120, 0.9), (144, 1.0)]))
    f[Feature.GAMING_PERFORMANCE] = _clamp(
        _ramp(s.chip_score, [(30, 0.05), (60, 0.35), (85, 0.7), (95, 0.9), (100, 1.0)])
        + (0.05 if s.refresh_hz >= 144 else 0.0)
    )
    f[Feature.STYLUS] = 1.0 if s.stylus else 0.0
    f[Feature.EXPANDABLE_STORAGE] = 1.0 if s.microsd else 0.0
    f[Feature.HEADPHONE_JACK] = 1.0 if s.headphone_jack else 0.0
    f[Feature.ACCESSIBILITY] = _clamp(
        {0: 0.3, 1: 0.6, 2: 0.9}[s.accessibility_suite] + (0.1 if s.screen_in >= 6.6 else 0.0)
    )
    f[Feature.DUAL_SIM] = 0.9 if s.dual_sim else 0.0
    return f
