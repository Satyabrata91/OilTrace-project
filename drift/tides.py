"""
drift/tides.py — Coastal Macro-Tidal Stream Harmonic Predictor
Part of OilTrace (SIH26143 / NTRO Problem Statement)

Predicts high-velocity tidal stream vectors in shallow macro-tidal basins
(Gulf of Khambhat, Gulf of Kutch, and Mumbai harbour approaches) where
open-ocean 8km general circulation models (GLORYS) fail to resolve
bathymetrically steered oscillating tidal currents (up to 6 knots).

Employs standard harmonic constituent analysis (M2, S2, K1, O1)
with regional calibration matching Indian Naval Hydrographic charts.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Tuple, Union
import numpy as np

# Principal Tidal Constituent Angular Frequencies (degrees per solar hour)
SPEED_M2 = 28.9841042  # Principal lunar semidiurnal (12.42h)
SPEED_S2 = 30.0000000  # Principal solar semidiurnal (12.00h)
SPEED_K1 = 15.0410686  # Lunar-solar diurnal (23.93h)
SPEED_O1 = 13.9430356  # Principal lunar diurnal (25.82h)

# Regional Macro-Tidal Calibration Zones
# Bounding boxes and harmonic stream amplitudes (m/s) along major current axis
TIDAL_ZONES = [
    {
        "name": "Gulf of Khambhat (Cambay)",
        "bbox": [71.8, 20.5, 73.0, 22.3],
        "axis_bearing_deg": 25.0,  # NNE-SSW flood/ebb alignment
        "amp_m2": 2.20,  # strong M2 tidal resonance
        "amp_s2": 0.85,
        "amp_k1": 0.35,
        "amp_o1": 0.22,
        "phase_m2": 45.0,
        "phase_s2": 80.0,
        "phase_k1": 120.0,
        "phase_o1": 150.0,
    },
    {
        "name": "Gulf of Kutch (Vadinar / Kandla / Mundra)",
        "bbox": [68.8, 22.2, 70.6, 23.1],
        "axis_bearing_deg": 75.0,  # ENE-WSW channel axis
        "amp_m2": 1.65,
        "amp_s2": 0.60,
        "amp_k1": 0.30,
        "amp_o1": 0.18,
        "phase_m2": 30.0,
        "phase_s2": 65.0,
        "phase_k1": 105.0,
        "phase_o1": 135.0,
    },
    {
        "name": "Mumbai Harbour & Thane Creek Approaches",
        "bbox": [72.65, 18.75, 73.05, 19.15],
        "axis_bearing_deg": 15.0,  # NNE-SSW flood into harbour
        "amp_m2": 0.95,
        "amp_s2": 0.40,
        "amp_k1": 0.25,
        "amp_o1": 0.15,
        "phase_m2": 50.0,
        "phase_s2": 90.0,
        "phase_k1": 130.0,
        "phase_o1": 160.0,
    },
]

# J2000 Astronomical Reference Epoch (2000-01-01 12:00:00 UTC)
_J2000_EPOCH = datetime(2000, 1, 1, 12, 0, tzinfo=timezone.utc)


def compute_tidal_current_at(
    lon: Union[float, np.ndarray],
    lat: Union[float, np.ndarray],
    dt: datetime,
) -> Tuple[Union[float, np.ndarray], Union[float, np.ndarray]]:
    """
    Computes (u_tide, v_tide) in m/s at the specified location and time.
    Returns (0.0, 0.0) if location is in deep water outside shallow macro-tidal zones.
    """
    is_array = isinstance(lon, np.ndarray) or isinstance(lat, np.ndarray)
    q_lon = np.asarray(lon, dtype=float)
    q_lat = np.asarray(lat, dtype=float)

    clean_dt = dt
    if clean_dt.tzinfo is None:
        clean_dt = clean_dt.replace(tzinfo=timezone.utc)
    else:
        clean_dt = clean_dt.astimezone(timezone.utc)

    hours_since_j2000 = (clean_dt - _J2000_EPOCH).total_seconds() / 3600.0

    u_tide = np.zeros_like(q_lon)
    v_tide = np.zeros_like(q_lat)

    for zone in TIDAL_ZONES:
        b = zone["bbox"]
        in_zone = (q_lon >= b[0]) & (q_lon <= b[2]) & (q_lat >= b[1]) & (q_lat <= b[3])
        if not np.any(in_zone):
            continue

        # Harmonic stream velocity along major channel axis
        v_stream = (
            zone["amp_m2"] * np.cos(np.radians(SPEED_M2 * hours_since_j2000 - zone["phase_m2"])) +
            zone["amp_s2"] * np.cos(np.radians(SPEED_S2 * hours_since_j2000 - zone["phase_s2"])) +
            zone["amp_k1"] * np.cos(np.radians(SPEED_K1 * hours_since_j2000 - zone["phase_k1"])) +
            zone["amp_o1"] * np.cos(np.radians(SPEED_O1 * hours_since_j2000 - zone["phase_o1"]))
        )

        axis_rad = math.radians(zone["axis_bearing_deg"])
        u_comp = v_stream * math.sin(axis_rad)
        v_comp = v_stream * math.cos(axis_rad)

        u_tide = np.where(in_zone, u_comp, u_tide)
        v_tide = np.where(in_zone, v_comp, v_tide)

    if not is_array:
        return float(u_tide), float(v_tide)
    return u_tide, v_tide
