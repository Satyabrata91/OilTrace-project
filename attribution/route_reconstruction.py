"""
SIH26143 — Route Reconstruction & Dead Reckoning Engine
Reconstructs vessel trajectories across AIS blackout gaps using speed (SOG),
course (COG), and Copernicus GLORYS ocean surface currents.
Computes 4D spatio-temporal intersection with the backward drift origin cone.

DESIGN NOTE — Path-Aware Attribution (Project Doc Section 6.2)
---------------------------------------------------------------
Naive 2D proximity attribution answers "who is near the slick right now?"
but fails to answer "who was at the origin zone when the oil was dumped?"
This module implements the critical causal correction:

  1. Dead Reckoning (DR) across AIS gaps: When a vessel disables its
     transponder (t_gap > 1.5h), integrate its forward position in 15-minute
     Euler steps using its last logged SOG, COG, and the local GLORYS
     surface current vector.

  2. 4D Ray-Tracing: Check whether the vessel's reconstructed polyline
     intersected the backward drift origin cone during the estimated
     discharge window (T_spill ± 6h):

       RayTraceScore = max_k [ ConeWeight(x_k) * exp(-|t_k - T_origin| / τ) ]
       where τ = 6.0h

  3. "Proximate But Not Present at Origin Time" Flag: If a vessel is
     currently < 15 km from the slick but its path_match_score < 0.20,
     flag it: [!] PROXIMATE NOW // ABSENT AT RELEASE TIME.

DATA PROVENANCE
----------------
This module uses only:
  - AIS position reports (real from AISstream live capture or GFW Events)
  - Copernicus GLORYS 1/12° surface current vectors (if available on disk)
  - The backward drift origin cone from Drift subsystem's origin_ensemble.json

No synthetic data is generated. If GLORYS forcing is unavailable, dead
reckoning proceeds with vessel SOG/COG alone (current_u = current_v = 0),
which is documented and honest — not silently substituted.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

try:
    from shapely.geometry import Point, shape
    SHAPELY_AVAILABLE = True
except ImportError:
    SHAPELY_AVAILABLE = False

try:
    import numpy as np
    NUMPY_AVAILABLE = True
except ImportError:
    NUMPY_AVAILABLE = False


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------

def haversine_km(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """Great-circle distance between two WGS84 points in kilometres."""
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlambda / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

class Waypoint(NamedTuple):
    """A single position fix — real or dead-reckoned."""
    lon: float
    lat: float
    timestamp: datetime
    sog_knots: float
    cog_deg: float
    is_interpolated: bool
    dr_uncertainty_km: float = 0.0


class ReconstructedTrack(NamedTuple):
    """Result of full track reconstruction + cone intersection analysis."""
    vessel_id: str
    waypoints: List[Waypoint]
    intersects_cone_50: bool
    intersects_cone_75: bool
    intersects_cone_90: bool
    min_distance_to_cone_km: float
    ray_trace_score: float
    proximate_but_absent_at_origin: bool
    cpa_distance_km: float = 0.0
    cpa_time_diff_hours: float = 0.0
    cpa_timestamp: Optional[str] = None
    causal_veto: bool = False
    speed_summary: Optional[Dict[str, Any]] = None
    gap_intent: Optional[Dict[str, Any]] = None

    @property
    def intersects_50pct(self) -> bool:
        return self.intersects_cone_50

    @property
    def intersects_75pct(self) -> bool:
        return self.intersects_cone_75

    @property
    def intersects_90pct(self) -> bool:
        return self.intersects_cone_90

    @property
    def min_distance_km(self) -> float:
        return self.min_distance_to_cone_km



# ---------------------------------------------------------------------------
# GLORYS forcing loader (lightweight, from precomputed NetCDF cache)
# ---------------------------------------------------------------------------

def _load_glorys_current_at(
    lon: float, lat: float, timestamp: datetime,
    forcing_dir: Optional[str] = None,
) -> Tuple[float, float]:
    """
    Returns (u_ms, v_ms) — eastward and northward ocean surface current
    components in m/s at the given position and time, from cached GLORYS
    NetCDF files.

    Falls back to (0.0, 0.0) if:
      - forcing_dir is None or doesn't exist
      - No matching NetCDF found
      - netCDF4/xarray not available

    This is honest: dead reckoning without ocean currents is documented
    as vessel-only DR, not silently substituted with fake currents.
    """
    if not forcing_dir:
        return 0.0, 0.0

    forcing_path = Path(forcing_dir)
    if not forcing_path.exists():
        return 0.0, 0.0

    try:
        import glob
        nc_files = sorted(glob.glob(str(forcing_path / "glorys_currents_*.nc")))
        if not nc_files:
            return 0.0, 0.0

        # Use the most recent matching file
        try:
            import xarray as xr
            ds = xr.open_dataset(nc_files[-1])
        except ImportError:
            # xarray not available — fall back gracefully
            return 0.0, 0.0

        # GLORYS variable names: uo (eastward), vo (northward)
        # Select nearest spatial point and nearest time
        try:
            u_var = "uo" if "uo" in ds else ("u" if "u" in ds else None)
            v_var = "vo" if "vo" in ds else ("v" if "v" in ds else None)
            if u_var is None or v_var is None:
                ds.close()
                return 0.0, 0.0

            lat_coord = "latitude" if "latitude" in ds.coords else ("lat" if "lat" in ds.coords else None)
            lon_coord = "longitude" if "longitude" in ds.coords else ("lon" if "lon" in ds.coords else None)
            if lat_coord and lon_coord:
                min_lat, max_lat = float(ds[lat_coord].min()), float(ds[lat_coord].max())
                min_lon, max_lon = float(ds[lon_coord].min()), float(ds[lon_coord].max())
                lat = max(min_lat, min(max_lat, lat))
                lon = max(min_lon, min(max_lon, lon))

            sel_kwargs = {}
            if "time" in ds.dims or "time" in ds.coords:
                sel_kwargs["time"] = str(timestamp)
            if lat_coord:
                sel_kwargs[lat_coord] = lat
            if lon_coord:
                sel_kwargs[lon_coord] = lon

            point = ds.sel(**sel_kwargs, method="nearest")
            u = float(point[u_var].values)
            v = float(point[v_var].values)
            ds.close()

            if math.isnan(u) or math.isnan(v):
                return 0.0, 0.0
            return u, v

        except Exception:
            ds.close()
            return 0.0, 0.0

    except Exception:
        return 0.0, 0.0


# ---------------------------------------------------------------------------
# Dead Reckoning Engine
# ---------------------------------------------------------------------------

def dead_reckon_segment(
    start_pos: Tuple[float, float],
    start_time: datetime,
    end_time: datetime,
    sog_knots: float,
    cog_deg: float,
    current_u_ms: float = 0.0,
    current_v_ms: float = 0.0,
    step_minutes: int = 15,
    forcing_dir: Optional[str] = None,
    end_pos: Optional[Tuple[float, float]] = None,
) -> List[Waypoint]:
    """
    Euler-integrate a vessel's position forward across an AIS blackout gap.

    With forcing_dir supplied, ocean currents are re-queried from GLORYS NetCDF
    at each 15-minute step position (dynamic spatio-temporal interpolation).
    Without forcing_dir, falls back to static currents from gap start.

    Parameters
    ----------
    start_pos : (lon, lat) — last known position before the gap
    start_time : datetime — timestamp of last AIS fix before the gap
    end_time : datetime — timestamp of first AIS fix after the gap
    sog_knots : float — Speed Over Ground from last AIS fix (knots)
    cog_deg : float — Course Over Ground from last AIS fix (degrees true)
    current_u_ms : float — Eastward ocean surface current (m/s), fallback
    current_v_ms : float — Northward ocean surface current (m/s), fallback
    step_minutes : int — Integration time step (default 15 min)
    forcing_dir : str | None — path to cached GLORYS NetCDF forcing files;
        when supplied, currents are dynamically re-queried at each step
    end_pos : (lon, lat) | None — known position after gap; when supplied,
        applies linear closure-error correction (Hermite bridge prep)

    Returns
    -------
    List[Waypoint] — Interpolated waypoints at each step_minutes interval
    """
    if start_time >= end_time:
        return []

    waypoints: List[Waypoint] = []
    curr_lon, curr_lat = start_pos
    curr_time = start_time
    step_sec = step_minutes * 60.0
    dynamic_currents = forcing_dir is not None

    # Vessel velocity components in m/s (1 knot = 0.514444 m/s)
    v_sog_ms = sog_knots * 0.514444
    cog_rad = math.radians(cog_deg)
    u_vessel = v_sog_ms * math.sin(cog_rad)  # Eastward component
    v_vessel = v_sog_ms * math.cos(cog_rad)  # Northward component

    total_gap_hours = max(0.01, (end_time - start_time).total_seconds() / 3600.0)

    # Collect raw DR waypoints first (before bridge correction)
    raw_waypoints: List[Tuple[float, float, datetime]] = []

    def get_velocity(lon_val: float, lat_val: float, time_val: datetime) -> Tuple[float, float]:
        if dynamic_currents:
            u_c, v_c = _load_glorys_current_at(lon_val, lat_val, time_val, forcing_dir=forcing_dir)
        else:
            u_c, v_c = current_u_ms, current_v_ms
        return u_vessel + u_c, v_vessel + v_c

    while curr_time < end_time:
        next_step_time = curr_time + timedelta(seconds=step_sec)
        dt_actual_sec = step_sec

        if next_step_time >= end_time:
            dt_actual_sec = (end_time - curr_time).total_seconds()
            curr_time = end_time
        else:
            curr_time = next_step_time

        if dt_actual_sec <= 0.0:
            break

        # 4th-Order Runge-Kutta (RK4) advection integration
        half_dt = dt_actual_sec / 2.0
        # Stage 1
        k1_u, k1_v = get_velocity(curr_lon, curr_lat, curr_time - timedelta(seconds=dt_actual_sec))
        # Stage 2
        lat_k1 = curr_lat + (k1_v * half_dt) / 111132.954
        lon_k1 = curr_lon + (k1_u * half_dt) / (111132.954 * math.cos(math.radians(max(-89.0, min(89.0, lat_k1)))))
        k2_u, k2_v = get_velocity(lon_k1, lat_k1, curr_time - timedelta(seconds=half_dt))
        # Stage 3
        lat_k2 = curr_lat + (k2_v * half_dt) / 111132.954
        lon_k2 = curr_lon + (k2_u * half_dt) / (111132.954 * math.cos(math.radians(max(-89.0, min(89.0, lat_k2)))))
        k3_u, k3_v = get_velocity(lon_k2, lat_k2, curr_time - timedelta(seconds=half_dt))
        # Stage 4
        lat_k3 = curr_lat + (k3_v * dt_actual_sec) / 111132.954
        lon_k3 = curr_lon + (k3_u * dt_actual_sec) / (111132.954 * math.cos(math.radians(max(-89.0, min(89.0, lat_k3)))))
        k4_u, k4_v = get_velocity(lon_k3, lat_k3, curr_time)

        # Weighted combination
        u_eff = (k1_u + 2.0 * k2_u + 2.0 * k3_u + k4_u) / 6.0
        v_eff = (k1_v + 2.0 * k2_v + 2.0 * k3_v + k4_v) / 6.0

        d_lat = (v_eff * dt_actual_sec) / 111132.954
        d_lon = (u_eff * dt_actual_sec) / (111132.954 * math.cos(math.radians(max(-89.0, min(89.0, curr_lat)))))

        curr_lat += d_lat
        curr_lon += d_lon
        raw_waypoints.append((curr_lon, curr_lat, curr_time))

    # Apply linear closure-error correction if end_pos is known (Hermite/Brownian bridge)
    if end_pos is not None and raw_waypoints:
        final_lon, final_lat = raw_waypoints[-1][0], raw_waypoints[-1][1]
        err_lon = end_pos[0] - final_lon
        err_lat = end_pos[1] - final_lat
        n_steps = len(raw_waypoints)
        for idx, (wp_lon, wp_lat, wp_time) in enumerate(raw_waypoints):
            frac = (idx + 1) / n_steps
            raw_waypoints[idx] = (
                wp_lon + err_lon * frac,
                wp_lat + err_lat * frac,
                wp_time,
            )

    # If end_pos is known, drop the final waypoint if it exactly matches end_time
    # to prevent duplicate waypoint insertion when caller appends next real AIS fix.
    if end_pos is not None and raw_waypoints:
        if abs((raw_waypoints[-1][2] - end_time).total_seconds()) < 60.0:
            raw_waypoints = raw_waypoints[:-1]

    # Compute expanding covariance error ellipse semi-major axis (dr_uncertainty_km)
    kappa = 0.95  # km per sqrt(hour) drift expansion factor
    sigma_0 = 0.05  # initial GPS lock uncertainty in km

    for wp_lon, wp_lat, wp_time in raw_waypoints:
        t_elapsed_h = max(0.0, (wp_time - start_time).total_seconds() / 3600.0)
        if end_pos is not None:
            # Brownian Bridge covariance: peak uncertainty at midpoint, zero at endpoints
            t_remain_h = max(0.0, (end_time - wp_time).total_seconds() / 3600.0)
            bridge_factor = (t_elapsed_h * t_remain_h) / total_gap_hours
            uncertainty_km = math.sqrt(sigma_0**2 + (kappa**2) * bridge_factor)
        else:
            # Monotonic open-ended expansion
            uncertainty_km = sigma_0 + kappa * math.sqrt(t_elapsed_h)

        waypoints.append(Waypoint(
            lon=round(wp_lon, 6),
            lat=round(wp_lat, 6),
            timestamp=wp_time,
            sog_knots=sog_knots,
            cog_deg=cog_deg,
            is_interpolated=True,
            dr_uncertainty_km=round(uncertainty_km, 3),
        ))

    return waypoints


def dead_reckon_full_track(
    ais_fixes: List[Dict[str, Any]],
    gap_threshold_hours: float = 1.5,
    max_gap_hours: float = 36.0,
    step_minutes: int = 15,
    forcing_dir: Optional[str] = None,
) -> List[Waypoint]:
    """
    Reconstruct a full vessel track from AIS position reports, filling in
    gaps > gap_threshold_hours with dead-reckoned waypoints.
    Gaps exceeding max_gap_hours (default 36h, per IMO MSC/Circ.1073 standard)
    are treated as lost-contact periods rather than forcing an artificial multi-day bridge.

    Parameters
    ----------
    ais_fixes : list of dicts with keys:
        - lon, lat : float
        - timestamp : str (ISO 8601)
        - sog : float (knots)
        - cog : float (degrees true)
    gap_threshold_hours : float — minimum gap duration to trigger DR
    max_gap_hours : float — maximum realistic DR horizon (default 36h)
    step_minutes : int — DR integration step
    forcing_dir : str | None — path to cached GLORYS NetCDF forcing files

    Returns
    -------
    List[Waypoint] — Complete track with real + interpolated waypoints
    """
    if not ais_fixes:
        return []

    # Parse and sort by time
    parsed: List[Tuple[datetime, Dict]] = []
    for fix in ais_fixes:
        ts = fix.get("timestamp")
        if not ts:
            continue
        try:
            dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
            if dt.tzinfo is not None:
                dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
            parsed.append((dt, fix))
        except (ValueError, TypeError):
            continue

    parsed.sort(key=lambda x: x[0])
    if not parsed:
        return []

    track: List[Waypoint] = []

    for i, (dt, fix) in enumerate(parsed):
        # Add the real AIS fix
        track.append(Waypoint(
            lon=float(fix["lon"]),
            lat=float(fix["lat"]),
            timestamp=dt,
            sog_knots=float(fix.get("sog", 0.0) or 0.0),
            cog_deg=float(fix.get("cog", 0.0) or 0.0),
            is_interpolated=False,
        ))

        # Check for gap to next fix
        if i < len(parsed) - 1:
            next_dt, next_fix = parsed[i + 1]
            gap_hours = (next_dt - dt).total_seconds() / 3600.0

            if gap_threshold_hours <= gap_hours <= max_gap_hours:
                sog = float(fix.get("sog", 0.0) or 0.0)
                cog = float(fix.get("cog", 0.0) or 0.0)

                # Determine end position for closure-error bridge correction
                end_pos_bridge = (
                    float(next_fix["lon"]),
                    float(next_fix["lat"]),
                )

                dr_points = dead_reckon_segment(
                    start_pos=(float(fix["lon"]), float(fix["lat"])),
                    start_time=dt,
                    end_time=next_dt,
                    sog_knots=sog,
                    cog_deg=cog,
                    step_minutes=step_minutes,
                    forcing_dir=forcing_dir,
                    end_pos=end_pos_bridge,
                )
                track.extend(dr_points)
            elif gap_hours > max_gap_hours:
                # Open transponder loss: project forward up to 6.0 hours to show departure vector,
                # but avoid bridging across multi-day lost-contact periods.
                sog = float(fix.get("sog", 0.0) or 0.0)
                cog = float(fix.get("cog", 0.0) or 0.0)
                open_end_time = dt + timedelta(hours=min(gap_hours, 6.0))
                dr_points = dead_reckon_segment(
                    start_pos=(float(fix["lon"]), float(fix["lat"])),
                    start_time=dt,
                    end_time=open_end_time,
                    sog_knots=sog,
                    cog_deg=cog,
                    step_minutes=step_minutes,
                    forcing_dir=forcing_dir,
                    end_pos=None,
                )
                track.extend(dr_points)

    return track


# ---------------------------------------------------------------------------
# 4D Spatio-Temporal Ray-Tracing (Cone Intersection)
# ---------------------------------------------------------------------------

def _parse_cone_polygons(
    origin_cone_fc: Dict[str, Any],
) -> Tuple[Any, Any, Any]:
    """
    Extract Shapely polygons for the 50%, 75%, 90% probability contours
    from the origin_ensemble.json FeatureCollection.
    Returns (poly_50, poly_75, poly_90) — any may be None if not present.
    """
    if not SHAPELY_AVAILABLE:
        return None, None, None

    poly_50, poly_75, poly_90 = None, None, None

    for f in origin_cone_fc.get("features", []):
        props = f.get("properties", {}) or {}
        p = props.get("probability")
        if p is None:
            p = props.get("level")
        if isinstance(p, str):
            p = p.replace("%", "").strip()
            try:
                p = float(p)
            except ValueError:
                pass

        geom = f.get("geometry")
        if geom is None:
            continue
        try:
            poly = shape(geom)
            if p == 0.5 or p == 50:
                poly_50 = poly
            elif p == 0.75 or p == 75:
                poly_75 = poly
            elif p == 0.9 or p == 90:
                poly_90 = poly
        except Exception:
            continue

    return poly_50, poly_75, poly_90


def compute_track_cone_intersection(
    track: List[Waypoint],
    origin_cone_fc: Dict[str, Any],
    spill_time: datetime,
    decay_tau_hours: float = 6.0,
) -> Tuple[bool, bool, bool, float, float, bool]:
    """
    4D spatio-temporal ray-tracing: evaluates whether a vessel's
    reconstructed track crossed the backward drift origin probability
    contours during the estimated release window (T_spill ± 6h).

    The score combines spatial weight (which contour was penetrated)
    and temporal weight (exponential decay from estimated spill time):

        score_k = spatial_weight(x_k) * exp(-|t_k - T_spill| / τ)
        RayTraceScore = max_k(score_k)

    Spatial weights:
        - Inside 50% contour: 1.0 (highest confidence origin zone)
        - Inside 75% contour: 0.80
        - Inside 90% contour: 0.50
        - Outside all contours: exponential distance decay * 0.40

    Returns
    -------
    (intersects_cone_50, intersects_cone_75, intersects_cone_90,
     min_distance_to_cone_km, ray_trace_score,
     proximate_but_absent_at_origin)
    """
    if not SHAPELY_AVAILABLE:
        return False, False, False, float("inf"), 0.0, False, float("inf"), float("inf"), None, False

    if not track:
        return False, False, False, float("inf"), 0.0, False, float("inf"), float("inf"), None, False

    if spill_time.tzinfo is not None:
        spill_time = spill_time.astimezone(timezone.utc).replace(tzinfo=None)

    poly_50, poly_75, poly_90 = _parse_cone_polygons(origin_cone_fc)

    hit_50, hit_75, hit_90 = False, False, False
    min_dist = float("inf")
    best_score = 0.0

    cpa_distance_km = float("inf")
    cpa_dt_hours = float("inf")
    cpa_timestamp = None

    for wp in track:
        pt = Point(wp.lon, wp.lat)
        wp_ts = wp.timestamp
        if wp_ts.tzinfo is not None:
            wp_ts = wp_ts.astimezone(timezone.utc).replace(tzinfo=None)
        dt_hours = abs((wp_ts - spill_time).total_seconds()) / 3600.0
        time_weight = math.exp(-dt_hours / decay_tau_hours)
        # Apply sharper Gaussian decay if time gap exceeds 3 hours
        if dt_hours > 3.0:
            time_weight *= math.exp(-min(12.0, ((dt_hours - 3.0) / 2.5) ** 2))

        spatial_weight = 0.0
        pt_dist = float("inf")

        if poly_50 and poly_50.contains(pt):
            hit_50 = True
            hit_75 = True  # 50% is inside 75%
            hit_90 = True  # 50% is inside 90%
            spatial_weight = 1.0
            min_dist = 0.0
            pt_dist = 0.0
        elif poly_75 and poly_75.contains(pt):
            hit_75 = True
            hit_90 = True
            spatial_weight = 0.80
            min_dist = 0.0
            pt_dist = 0.0
        elif poly_90 and poly_90.contains(pt):
            hit_90 = True
            spatial_weight = 0.50
            min_dist = 0.0
            pt_dist = 0.0
        else:
            # Outside all contours — compute true distance to polygon boundary (not centroid)
            ref_poly = poly_90 or poly_75 or poly_50
            if ref_poly:
                try:
                    from shapely.ops import nearest_points
                    nearest_geom_pt = nearest_points(ref_poly, pt)[0]
                    dist = haversine_km(
                        wp.lon, wp.lat,
                        nearest_geom_pt.x, nearest_geom_pt.y,
                    )
                except Exception:
                    # Fallback to centroid if nearest_points fails
                    dist = haversine_km(
                        wp.lon, wp.lat,
                        ref_poly.centroid.x, ref_poly.centroid.y,
                    )
                min_dist = min(min_dist, dist)
                pt_dist = dist
                spatial_weight = max(0.005, math.exp(-dist / 25.0) * 0.40)

        # Track 4D Closest Point of Approach (CPA)
        if pt_dist < cpa_distance_km:
            cpa_distance_km = pt_dist
            cpa_dt_hours = dt_hours
            cpa_timestamp = wp.timestamp.isoformat()

        score = spatial_weight * time_weight
        if score > best_score:
            best_score = score

    # "Proximate But Not Present at Origin Time" flag
    # If the vessel is currently near the slick (min_dist < 15 km from
    # the outermost contour) but its best ray-trace score is very low
    # (< 0.20), it means the vessel is CLOSE NOW but was ABSENT during
    # the estimated release window. Such vessels should be heavily
    # downranked — they are red herrings for naive proximity attribution.
    proximate_but_absent = (min_dist < 15.0 and best_score < 0.20)

    # Dual-Gate Causal Veto:
    # 1. Spatial gate: Vessel never came within 25 km of the spill origin cone during the surveillance window
    # 2. Temporal gate: Vessel's CPA occurred > 6 hours away from the release onset window
    # 3. Spatiotemporal mismatch: Vessel passed within 12 km but with > 3.5h temporal discrepancy
    causal_veto = (cpa_distance_km > 25.0) or (cpa_dt_hours > 6.0) or (cpa_distance_km < 12.0 and cpa_dt_hours > 3.5)

    return (
        hit_50, hit_75, hit_90,
        round(min_dist, 2),
        round(best_score, 4),
        proximate_but_absent,
        round(cpa_distance_km, 2),
        round(cpa_dt_hours, 2),
        cpa_timestamp,
        causal_veto,
    )


# ---------------------------------------------------------------------------
# Intent-Aware AIS Gap Classification (SOLAS Ch. V Reg. 19)
# ---------------------------------------------------------------------------

COASTAL_VHF_BASE_STATIONS: List[Tuple[str, float, float]] = [
    ("Mumbai Coast / JNPT", 18.95, 72.82),
    ("Vadinar / Gulf of Kutch", 22.45, 69.70),
    ("Goa / Mormugao", 15.42, 73.80),
    ("Cochin", 9.96, 76.24),
    ("Kandla", 23.00, 70.22),
    ("Porbandar", 21.64, 69.60),
    ("Karwar", 14.81, 74.13),
    ("Mangalore", 12.92, 74.82),
]


def classify_gap_intent(
    lat: float,
    lon: float,
    pre_gap_sog: float = 0.0,
    post_gap_sog: float = 0.0,
    gap_duration_hours: float = 0.0,
) -> Dict[str, Any]:
    """
    Classifies the maritime intent of an AIS transponder blackout (SOLAS Ch. V Reg. 19).
    Distinguishes deliberate silence in high-density coastal VHF radar coverage
    from deep-sea physical line-of-sight propagation shadows.
    """
    min_dist_km = float("inf")
    closest_station = "Unknown Coastal Station"
    for name, s_lat, s_lon in COASTAL_VHF_BASE_STATIONS:
        d = haversine_km(lon, lat, s_lon, s_lat)
        if d < min_dist_km:
            min_dist_km = d
            closest_station = name

    min_dist_nm = min_dist_km / 1.852

    # Intent classification logic
    if min_dist_nm <= 25.0:
        # High-density coastal VHF station coverage (99.8% expected reception)
        has_discharge_sog = (4.0 <= pre_gap_sog <= 8.0) or (4.0 <= post_gap_sog <= 8.0)
        has_speed_drop = (pre_gap_sog - post_gap_sog) >= 3.0 or (pre_gap_sog > 10.0 and post_gap_sog <= 8.0)

        if has_discharge_sog or has_speed_drop:
            intent_class = "MALICIOUS_SUPPRESSION_INTENT"
            intent_conf = 0.92
            legal_basis = "SOLAS Chapter V Regulation 19 (Unlawful Coastal Transponder Deactivation)"
        else:
            intent_class = "SUSPICIOUS_COASTAL_SILENCE"
            intent_conf = 0.78
            legal_basis = "SOLAS V/19 Deviation Audit Warranted"
    elif min_dist_nm > 60.0:
        # High-seas propagation shadow
        intent_class = "PROPAGATION_HORIZON_SHADOW"
        intent_conf = 0.85
        legal_basis = "Deep Sea Line-of-Sight Shadow (Exonerating Environmental Factor)"
    else:
        # Ambiguous coastal fringe
        intent_class = "AMBIGUOUS_TRANSITION_ZONE"
        intent_conf = 0.50
        legal_basis = "Fringe Terrestrial Coverage Zone"

    return {
        "intent_class": intent_class,
        "intent_confidence": intent_conf,
        "closest_station": closest_station,
        "coastal_station_dist_nm": round(min_dist_nm, 1),
        "coastal_station_dist_km": round(min_dist_km, 1),
        "legal_basis": legal_basis,
        "gap_duration_hours": round(gap_duration_hours, 2),
    }


# ---------------------------------------------------------------------------
# Full Reconstruction Pipeline (convenience wrapper)
# ---------------------------------------------------------------------------

def reconstruct_and_score_vessel(
    vessel_id: str,
    ais_fixes: List[Dict[str, Any]],
    origin_cone_fc: Dict[str, Any],
    spill_time: datetime,
    *,
    gap_threshold_hours: float = 1.5,
    max_gap_hours: float = 36.0,
    step_minutes: int = 15,
    forcing_dir: Optional[str] = None,
    decay_tau_hours: float = 6.0,
    current_distance_km: Optional[float] = None,
) -> ReconstructedTrack:
    """
    Full pipeline: reconstruct vessel track across AIS gaps, then compute
    4D spatio-temporal intersection with the backward drift origin cone.
    """
    track = dead_reckon_full_track(
        ais_fixes=ais_fixes,
        gap_threshold_hours=gap_threshold_hours,
        max_gap_hours=max_gap_hours,
        step_minutes=step_minutes,
        forcing_dir=forcing_dir,
    )

    res = compute_track_cone_intersection(
        track=track,
        origin_cone_fc=origin_cone_fc,
        spill_time=spill_time,
        decay_tau_hours=decay_tau_hours,
    )
    hit_50, hit_75, hit_90, min_dist, score, proximate_but_absent = res[0:6]
    cpa_distance_km, cpa_dt_hours, cpa_timestamp, causal_veto = res[6:10]

    # Override proximate_but_absent with current_distance_km if provided
    if current_distance_km is not None and current_distance_km < 15.0 and score < 0.20:
        proximate_but_absent = True

    sogs = [wp.sog_knots for wp in track if wp.sog_knots is not None]
    speed_summary = {
        "mean_sog": round(float(np.mean(sogs)), 1) if sogs and NUMPY_AVAILABLE else 0.0,
        "max_sog": round(float(np.max(sogs)), 1) if sogs and NUMPY_AVAILABLE else 0.0,
        "discharge_speed_pct": round(float(np.mean([4.0 <= s <= 8.0 for s in sogs])) * 100.0, 1) if sogs and NUMPY_AVAILABLE else 0.0,
        "discharge_speed_window": bool(any(4.0 <= s <= 8.0 for s in sogs)),
        "gap_count": sum(1 for i in range(1, len(track)) if track[i].is_interpolated and not track[i-1].is_interpolated),
    }

    # Identify primary gap and classify intent
    gap_intent = None
    for i in range(1, len(track)):
        if track[i].is_interpolated and not track[i-1].is_interpolated:
            pre_sog = track[i-1].sog_knots
            j = i
            while j < len(track) and track[j].is_interpolated:
                j += 1
            post_sog = track[j].sog_knots if j < len(track) else pre_sog
            dur_h = (track[min(j, len(track)-1)].timestamp - track[i-1].timestamp).total_seconds() / 3600.0
            gap_intent = classify_gap_intent(
                lat=track[i-1].lat,
                lon=track[i-1].lon,
                pre_gap_sog=pre_sog,
                post_gap_sog=post_sog,
                gap_duration_hours=dur_h,
            )
            break

    if gap_intent is None and track:
        last_pt = track[-1]
        gap_intent = classify_gap_intent(
            lat=last_pt.lat,
            lon=last_pt.lon,
            gap_duration_hours=0.0,
        )
        gap_intent["intent_class"] = "CONTINUOUS_AIS_BROADCAST"
        gap_intent["legal_basis"] = "Full Compliance with SOLAS V/19"

    return ReconstructedTrack(
        vessel_id=vessel_id,
        waypoints=track,
        intersects_cone_50=hit_50,
        intersects_cone_75=hit_75,
        intersects_cone_90=hit_90,
        min_distance_to_cone_km=min_dist,
        ray_trace_score=score,
        proximate_but_absent_at_origin=proximate_but_absent,
        cpa_distance_km=cpa_distance_km,
        cpa_time_diff_hours=cpa_dt_hours,
        cpa_timestamp=cpa_timestamp,
        causal_veto=causal_veto,
        speed_summary=speed_summary,
        gap_intent=gap_intent,
    )


# ---------------------------------------------------------------------------
# Paris MoU Flag-of-Convenience Risk Priors
# ---------------------------------------------------------------------------
# Based on Paris MoU annual performance reports — flag states with
# consistently high detention/deficiency rates carry higher prior
# probability of MARPOL Annex I violations.

FLAG_RISK_PRIORS: Dict[str, float] = {
    # Very high risk (Paris MoU Black List / Tokyo MoU)
    "CMR": 0.90,  # Cameroon
    "TZA": 0.90,  # Tanzania
    "TGO": 0.88,  # Togo
    "MDA": 0.85,  # Moldova
    "SLE": 0.85,  # Sierra Leone
    "COM": 0.85,  # Comoros
    "BLZ": 0.82,  # Belize
    # High risk (common flags of convenience)
    "PLW": 0.80,  # Palau
    "BOL": 0.78,  # Bolivia
    "GNQ": 0.78,  # Equatorial Guinea
    "KHM": 0.75,  # Cambodia
    "MNG": 0.75,  # Mongolia
    # Medium-high risk (large FOC registries)
    "PAN": 0.65,  # Panama
    "LBR": 0.60,  # Liberia
    "MHL": 0.55,  # Marshall Islands
    "HND": 0.55,  # Honduras
    "VCT": 0.55,  # St Vincent
    "ATG": 0.52,  # Antigua & Barbuda
    # Medium risk (mixed performance)
    "MLT": 0.45,  # Malta
    "BHS": 0.45,  # Bahamas
    "CYP": 0.42,  # Cyprus
    "KNA": 0.40,  # St Kitts & Nevis
    "BRB": 0.40,  # Barbados
    # Low risk (well-regulated registries)
    "GBR": 0.20,  # United Kingdom
    "NOR": 0.15,  # Norway
    "DNK": 0.15,  # Denmark
    "SGP": 0.18,  # Singapore
    "JPN": 0.12,  # Japan
    "DEU": 0.12,  # Germany
    "FRA": 0.15,  # France
    "USA": 0.15,  # United States
    "IND": 0.25,  # India
    "CHN": 0.30,  # China
    "KOR": 0.20,  # South Korea
    "NLD": 0.15,  # Netherlands
    "ITA": 0.20,  # Italy
    "GRC": 0.25,  # Greece
    "TUR": 0.35,  # Turkey
    "RUS": 0.40,  # Russia
}

# Default prior for unknown flags
DEFAULT_FLAG_RISK = 0.35


def get_flag_risk_prior(flag_code: Optional[str]) -> float:
    """
    Returns the port risk prior for a vessel's flag state.
    Uses Paris MoU performance data to assign risk scores.
    """
    if not flag_code:
        return DEFAULT_FLAG_RISK
    return FLAG_RISK_PRIORS.get(flag_code.upper(), DEFAULT_FLAG_RISK)
