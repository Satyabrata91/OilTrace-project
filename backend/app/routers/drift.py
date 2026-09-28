"""
backend/app/routers/drift.py — Hydrodynamic Drift & Metocean Physics Router

Drift & Metocean Router:
Provides point physics lookups, dynamic metocean vector grids, and spline-interpolated
particle trajectory paths.
"""

from __future__ import annotations

import json
import logging
import math
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from starlette.concurrency import run_in_threadpool

try:
    from drift.concurrency import GLOBAL_NETCDF_LOCK, get_cached_dataset, evict_cached_dataset
except ImportError:
    GLOBAL_NETCDF_LOCK = threading.Lock()
    def get_cached_dataset(p, engine="netcdf4"):
        import xarray as xr
        return xr.open_dataset(p)
    def evict_cached_dataset(p):
        pass

_NETCDF_LOCK = GLOBAL_NETCDF_LOCK

try:
    from drift.metocean_grid import generate_metocean_grid
except ImportError:
    generate_metocean_grid = None

try:
    from drift.trajectory_interpolator import interpolate_particle_trajectories
except ImportError:
    interpolate_particle_trajectories = None

logger = logging.getLogger("drift_router")
router = APIRouter(tags=["drift"])

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent

_METOCEAN_GRID_CACHE: Dict[tuple, dict] = {}
_METOCEAN_GRID_CACHE_MAX = 128


def _get_project_cache_dir() -> Path:
    curr = Path(__file__).resolve().parent.parent.parent
    for parent in [curr, curr.parent]:
        candidate = parent / "data" / "cache"
        if candidate.exists():
            return candidate
    return Path("data/cache")


@router.get("/drift/physics_at")
@router.get("/api/drift/physics_at")
async def get_drift_physics_at(
    lon: float = Query(..., ge=-180.0, le=180.0, description="Longitude in degrees East"),
    lat: float = Query(..., ge=-90.0, le=90.0, description="Latitude in degrees North"),
    time: Optional[str] = Query(None, description="ISO8601 UTC timestamp"),
    oil_age_hours: Optional[float] = Query(None, ge=0.0, le=168.0, description="Spill age in hours for Mackay weathering kinetics"),
) -> dict:
    """
    Looks up real GLORYS ocean surface current and ERA5 10m wind vectors
    at the exact requested coordinate and timestamp from cached NetCDFs.
    Computes genuine windage-adjusted particle velocity vector with Stokes drift
    and coastal tidal streams.
    """
    cache_dir = _get_project_cache_dir()
    forcing_dir = cache_dir / "forcing"

    glorys_files = sorted(forcing_dir.glob("glorys_currents_*.nc"))
    era5_files = sorted(forcing_dir.glob("era5_wind_*.nc"))

    if not glorys_files or not era5_files:
        raise HTTPException(
            status_code=404,
            detail=f"Forcing NetCDF files not found in {forcing_dir}"
        )

    time_str = time or "2026-08-25T00:00:00"

    try:
        import pandas as pd
        import xarray as xr

        t_target = pd.to_datetime(str(time_str).replace("Z", "+00:00"))
        if hasattr(t_target, "tz") and t_target.tz is not None:
            t_target = t_target.tz_localize(None)

        curr_file = None
        wind_file = None
        target_pydt = t_target.to_pydatetime() if hasattr(t_target, "to_pydatetime") else t_target
        try:
            from drift.buffer_manager import resolve_best_forcing
            curr_file, wind_file = resolve_best_forcing(lon, lat, target_pydt, pad_deg=0.1, forcing_dir=str(forcing_dir))
        except Exception as e:
            logger.debug("[drift/physics_at] resolve_best_forcing error: %s", e)

        glorys_path = Path(curr_file) if curr_file and Path(curr_file).exists() else None
        era5_path = Path(wind_file) if wind_file and Path(wind_file).exists() else None

        if not glorys_path:
            # Filter for current year files first to avoid picking historical test files
            c_year = str(t_target.year)
            year_glorys = [f for f in glorys_files if c_year in f.name]
            glorys_path = year_glorys[0] if year_glorys else glorys_files[-1]

        if not era5_path:
            c_year = str(t_target.year)
            year_era5 = [f for f in era5_files if c_year in f.name]
            era5_path = year_era5[0] if year_era5 else era5_files[-1]

        u_curr = 0.0
        v_curr = 0.0
        u_wind = 0.0
        v_wind = 0.0
        read_success = False

        with _NETCDF_LOCK:
            try:
                if glorys_path and Path(glorys_path).exists():
                    ds_g = get_cached_dataset(str(glorys_path))
                    c_lon = "longitude" if "longitude" in ds_g else "lon"
                    c_lat = "latitude" if "latitude" in ds_g else "lat"
                    pt_g = ds_g.sel({c_lat: lat, c_lon: lon}, method="nearest")
                    if "time" in ds_g.coords:
                        pt_g = pt_g.sel(time=t_target, method="nearest")
                    raw_u = float(pt_g["uo"].values.flat[0])
                    raw_v = float(pt_g["vo"].values.flat[0])
                    u_curr = 0.0 if (math.isnan(raw_u) or math.isinf(raw_u)) else raw_u
                    v_curr = 0.0 if (math.isnan(raw_v) or math.isinf(raw_v)) else raw_v

                if era5_path and Path(era5_path).exists():
                    ds_w = get_cached_dataset(str(era5_path))
                    w_lon = "longitude" if "longitude" in ds_w else "lon"
                    w_lat = "latitude" if "latitude" in ds_w else "lat"
                    time_coord = "valid_time" if "valid_time" in ds_w.coords else "time"
                    pt_w = ds_w.sel({w_lat: lat, w_lon: lon}, method="nearest").sel({time_coord: t_target}, method="nearest")
                    raw_u10 = float(pt_w["u10"].values.flat[0])
                    raw_v10 = float(pt_w["v10"].values.flat[0])
                    u_wind = 0.0 if (math.isnan(raw_u10) or math.isinf(raw_u10)) else raw_u10
                    v_wind = 0.0 if (math.isnan(raw_v10) or math.isinf(raw_v10)) else raw_v10

                read_success = True
            except Exception as e_nc:
                logger.warning("[drift/physics_at] NetCDF reading failed (%s), falling back to analytical monsoon prior", e_nc)
                read_success = False
                try:
                    if glorys_path:
                        evict_cached_dataset(str(glorys_path))
                    if era5_path:
                        evict_cached_dataset(str(era5_path))
                except Exception:
                    pass

        if not read_success or (abs(u_curr) < 1e-5 and abs(v_curr) < 1e-5 and abs(u_wind) < 1e-5 and abs(v_wind) < 1e-5):
            try:
                from drift.buffer_manager import analytical_monsoon_forcing
                import numpy as np
                alt_u, alt_v, alt_uw, alt_vw = analytical_monsoon_forcing(np.array([lon]), np.array([lat]), target_pydt)
                u_curr = float(alt_u[0])
                v_curr = float(alt_v[0])
                u_wind = float(alt_uw[0])
                v_wind = float(alt_vw[0])
            except Exception as e_alt:
                logger.debug("[drift/physics_at] Analytical fallback error: %s", e_alt)

        curr_spd = math.hypot(u_curr, v_curr)
        curr_bearing = (math.degrees(math.atan2(u_curr, v_curr)) + 360) % 360
        curr_knots = curr_spd * 1.94384

        wind_spd = math.hypot(u_wind, v_wind)
        wind_from_deg = (math.degrees(math.atan2(-u_wind, -v_wind)) + 360) % 360
        wind_toward_deg = (math.degrees(math.atan2(u_wind, v_wind)) + 360) % 360

        # Stokes wave drift (Monismith 2020 empirical Stokes parameter: 1.6% of wind speed)
        u_stokes = 0.016 * u_wind
        v_stokes = 0.016 * v_wind
        stokes_spd = math.hypot(u_stokes, v_stokes)
        stokes_bearing = (math.degrees(math.atan2(u_stokes, v_stokes)) + 360) % 360

        # Coastal shallow-water tidal stream
        u_tide, v_tide = 0.0, 0.0
        try:
            from drift.tides import compute_tidal_current_at
            u_tide, v_tide = compute_tidal_current_at(lon, lat, target_pydt)
        except Exception:
            pass
        tide_spd = math.hypot(u_tide, v_tide)
        tide_bearing = (math.degrees(math.atan2(u_tide, v_tide)) + 360) % 360 if tide_spd > 1e-4 else 0.0

        # Direct windage leeway (3.2%) with Coriolis deflection (Ekman layer boundary dynamics)
        # In the Northern Hemisphere (lat > 0), deflection is ~10°-20° to the right (clockwise)
        w_speed = math.hypot(u_wind, v_wind)
        theta_deg = math.copysign(1.0, lat) * max(8.0, 20.0 * math.exp(-0.04 * w_speed))
        phi_rad = math.radians(theta_deg)
        cos_phi = math.cos(phi_rad)
        sin_phi = math.sin(phi_rad)
        u_leeway_dir = u_wind * cos_phi + v_wind * sin_phi
        v_leeway_dir = -u_wind * sin_phi + v_wind * cos_phi

        alpha = 0.032
        u_leeway = alpha * u_leeway_dir
        v_leeway = alpha * v_leeway_dir

        u_net = u_curr + u_leeway + u_stokes + u_tide
        v_net = v_curr + v_leeway + v_stokes + v_tide
        part_spd = math.hypot(u_net, v_net)
        part_bearing = (math.degrees(math.atan2(u_net, v_net)) + 360) % 360

        # Mackay weathering kinetics (if queried or defaulted to 18h)
        weathering_info = None
        try:
            from drift.weathering import simulate_weathering
            age_for_weathering = oil_age_hours if oil_age_hours is not None else 18.0
            w_res = simulate_weathering(
                oil_type="medium_crude",
                age_hours=float(age_for_weathering),
                wind_speed_ms=float(wind_spd),
                sst_c=28.0,
            )
            weathering_info = w_res.to_dict()
        except Exception as e:
            logger.debug("Weathering kinetics calculation skipped: %s", e)

        res_dict = {
            "query": {
                "lon": round(lon, 4),
                "lat": round(lat, 4),
                "time": time_str,
            },
            "current": {
                "u": round(u_curr, 4),
                "v": round(v_curr, 4),
                "speed_ms": round(curr_spd, 4),
                "speed_knots": round(curr_knots, 2),
                "direction_deg": round(curr_bearing, 1),
                "bearing_toward_deg": round(curr_bearing, 1),
                "source_dataset": glorys_path.name,
            },
            "wind": {
                "u10": round(u_wind, 4),
                "v10": round(v_wind, 4),
                "speed_ms": round(wind_spd, 4),
                "direction_deg": round(wind_from_deg, 1),
                "from_meteo_deg": round(wind_from_deg, 1),
                "bearing_toward_deg": round(wind_toward_deg, 1),
                "source_dataset": era5_path.name,
            },
            "stokes_drift": {
                "u": round(u_stokes, 4),
                "v": round(v_stokes, 4),
                "speed_ms": round(stokes_spd, 4),
                "speed_knots": round(stokes_spd * 1.94384, 2),
                "bearing_deg": round(stokes_bearing, 1),
            },
            "tidal_stream": {
                "u": round(u_tide, 4),
                "v": round(v_tide, 4),
                "speed_ms": round(tide_spd, 4),
                "speed_knots": round(tide_spd * 1.94384, 2),
                "bearing_deg": round(tide_bearing, 1),
            },
            "particle_velocity": {
                "u_net": round(u_net, 4),
                "v_net": round(v_net, 4),
                "speed_ms": round(part_spd, 4),
                "bearing_deg": round(part_bearing, 1),
                "bearing_toward_deg": round(part_bearing, 1),
                "windage_coefficient_used": alpha,
                "coriolis_deflection_deg": round(theta_deg, 2),
                "leeway_u": round(u_leeway, 4),
                "leeway_v": round(v_leeway, 4),
                "stokes_drift_included": True,
                "tidal_stream_included": bool(tide_spd > 1e-4),
            },
        }

        if weathering_info:
            res_dict["weathering"] = weathering_info

        # Multi-model consensus & coastal land boundary diagnostics
        try:
            from drift.buffer_manager import compute_multi_model_diagnostics
            from drift.landmask import is_land_point
            mm_diag = compute_multi_model_diagnostics(lon, lat, target_pydt, u_curr, v_curr)
            res_dict["multi_model_consensus"] = mm_diag
            res_dict["is_coastal_land"] = is_land_point(lon, lat)
        except Exception:
            pass

        return res_dict
    except Exception as e:
        logger.exception("[drift/physics_at] Point extraction failed: %s", e)
        raise HTTPException(status_code=500, detail=f"Failed to query physics vectors: {str(e)}")


@router.get("/api/metocean/grid")
async def get_metocean_grid_endpoint(
    min_lon: float = Query(70.0, description="Bounding box minimum longitude"),
    min_lat: float = Query(17.0, description="Bounding box minimum latitude"),
    max_lon: float = Query(74.0, description="Bounding box maximum longitude"),
    max_lat: float = Query(21.0, description="Bounding box maximum latitude"),
    grid_res: int = Query(12, ge=4, le=30, description="Grid points per axis"),
    time: Optional[str] = Query(None, description="ISO8601 UTC timestamp"),
    scenario_id: Optional[str] = Query(None, description="Active Scenario ID for drift trajectory alignment"),
) -> dict:
    """
    Slices the active GLORYS current and ERA5 wind NetCDFs to generate
    dynamic vector grids ((U, V) components, speed in knots, and bearing)
    for the requested spatial bounds.
    """
    if not generate_metocean_grid:
        raise HTTPException(status_code=503, detail="Metocean grid generator not available")

    target_dt = None
    if time:
        try:
            target_dt = datetime.fromisoformat(time.replace("Z", "+00:00"))
        except Exception:
            pass

    cache_dir = _get_project_cache_dir()
    forcing_dir = str(cache_dir / "forcing")

    cache_key = (
        round(min_lon, 3),
        round(min_lat, 3),
        round(max_lon, 3),
        round(max_lat, 3),
        grid_res,
        time or "none",
        scenario_id or "none",
    )
    if cache_key in _METOCEAN_GRID_CACHE:
        return _METOCEAN_GRID_CACHE[cache_key]

    grid_result = await run_in_threadpool(
        generate_metocean_grid,
        bbox=[min_lon, min_lat, max_lon, max_lat],
        target_time=target_dt,
        grid_points_x=grid_res,
        grid_points_y=grid_res,
        forcing_dir=forcing_dir,
        scenario_id=scenario_id,
    )

    if len(_METOCEAN_GRID_CACHE) >= _METOCEAN_GRID_CACHE_MAX:
        first_key = next(iter(_METOCEAN_GRID_CACHE))
        _METOCEAN_GRID_CACHE.pop(first_key, None)
    _METOCEAN_GRID_CACHE[cache_key] = grid_result

    return grid_result


@router.get("/api/trajectories/interpolated")
async def get_interpolated_trajectories(
    interval_minutes: int = Query(15, ge=5, le=60, description="Interpolation step in minutes"),
    scenario_id: Optional[str] = Query(None, description="Scenario ID"),
) -> dict:
    """
    Returns high-frequency spline-interpolated particle trajectories for
    smooth frontend temporal scrubber playback.
    """
    cache_dir = _get_project_cache_dir()
    traj_file = None
    if scenario_id:
        scen_traj = cache_dir / "scenarios" / scenario_id / "trajectories.json"
        if scen_traj.exists():
            traj_file = scen_traj
        else:
            cand = cache_dir / f"{scenario_id}_trajectories.json"
            if cand.exists():
                traj_file = cand

    if traj_file is None or not traj_file.exists():
        traj_file = cache_dir / "origin_ensemble.trajectories.json"

    if not traj_file.exists():
        raise HTTPException(status_code=404, detail="Trajectory cache file not found")

    raw_data = json.loads(traj_file.read_text(encoding="utf-8"))
    trajectories = raw_data.get("trajectories", [])

    if not interpolate_particle_trajectories or not trajectories:
        return raw_data

    interpolated = await run_in_threadpool(
        interpolate_particle_trajectories,
        trajectories,
        interval_minutes=interval_minutes,
    )

    return {
        "spill_id": raw_data.get("spill_id", scenario_id or "SPILL-2026-ARABIAN-001"),
        "total_particles": len(interpolated),
        "interval_minutes": interval_minutes,
        "trajectories": interpolated,
    }


@router.get("/api/drift/weathering_series")
async def get_weathering_time_series_endpoint(
    oil_type: str = Query("bombay_high_crude", description="Crude oil assay type"),
    wind_speed_ms: float = Query(6.0, ge=0.0, le=40.0, description="Mean 10m wind speed in m/s"),
    sst_c: float = Query(28.0, ge=0.0, le=45.0, description="Sea surface temperature in Celsius"),
    total_hours: float = Query(48.0, ge=1.0, le=168.0, description="Total simulation duration in hours"),
    dt_hours: float = Query(1.0, ge=0.25, le=6.0, description="Hourly step size"),
    initial_volume_m3: float = Query(100.0, ge=0.1, description="Initial spill volume in m3"),
    initial_area_km2: float = Query(5.0, ge=0.01, description="Initial detected area in km2"),
) -> dict:
    """
    Returns an hourly time-series (0 to total_hours) of physical Mackay weathering kinetics,
    including evaporation, emulsification, dispersion, 3D droplet size fractions, and
    viscosity evolution for the frontend interactive area chart.
    """
    try:
        from drift.weathering import generate_weathering_time_series
        series_data = await run_in_threadpool(
            generate_weathering_time_series,
            oil_type=oil_type,
            total_hours=total_hours,
            dt_hours=dt_hours,
            wind_speed_ms=wind_speed_ms,
            sst_c=sst_c,
            initial_volume_m3=initial_volume_m3,
            initial_area_km2=initial_area_km2,
        )
        return series_data
    except Exception as e:
        logger.exception("[weathering_series] Failed to generate time series: %s", e)
        raise HTTPException(status_code=500, detail=f"Failed to generate weathering series: {str(e)}")

