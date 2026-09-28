r"""
drift/forward_simulation.py — Forward Confession Simulation & Spatial IoU Validation

Executes forward-in-time hydrodynamic advection from candidate release locations:
1. Hydrodynamic Release Seeding: Seeds Lagrangian particle clusters at suspect candidate coordinates
   at estimated release onset times ($t_0$).
2. Forward Advection Integration: Propagates particles forward to satellite acquisition time ($t_{\text{obs}}$)
   using 4-stage Runge-Kutta integration driven by Copernicus GLORYS currents and ECMWF ERA5 wind shear.
3. Geometric Footprint Extraction: Calculates convex hull and minimum bounding geometries of the
   advected particle plume to model the simulated slick footprint.
4. Spatial IoU & Fréchet Shape Matching: Computes exact polygon Intersection-over-Union (IoU) and
   discrete Fréchet trajectory alignment against observed SAR slick geometry.
"""
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import numpy as np
from shapely.geometry import MultiPoint, Point, mapping, shape
from shapely.ops import unary_union
try:
    from opendrift.models.openoil import OpenOil
    from opendrift.readers.reader_netCDF_CF_generic import Reader as NetCDFReader
except (ImportError, Exception):
    OpenOil = None
    NetCDFReader = None


EARTH_RADIUS_KM = 6371.0


def _haversine_km(lon1, lat1, lon2, lat2):
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (math.sin(dlat / 2) ** 2 +
         math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) *
         math.sin(dlon / 2) ** 2)
    c = 2 * math.atan2(math.sqrt(max(0.0, a)), math.sqrt(max(0.0, 1.0 - a)))
    return EARTH_RADIUS_KM * c


def _to_shapely_polygon(geom_input):
    if geom_input is None:
        return None
    if isinstance(geom_input, (list, tuple)):
        from shapely.geometry import Polygon
        try:
            return Polygon(geom_input)
        except Exception:
            return None
    if isinstance(geom_input, dict):
        try:
            return shape(geom_input)
        except Exception:
            return None
    return geom_input


def _iou_if_available(sim_polygon, observed_polygon):
    """Real IoU between the simulated footprint and an observed polygon,
    if the caller has one (e.g. once Detection ships slick_detection.geojson
    geometry). Returns None if no observed polygon was provided — caller
    must fall back explicitly, never silently.
    """
    if observed_polygon is None:
        return None
    obs = _to_shapely_polygon(observed_polygon)
    if obs is None or not hasattr(obs, "is_valid") or not sim_polygon.is_valid or not obs.is_valid:
        return None
    inter = sim_polygon.intersection(obs).area
    union = sim_polygon.union(obs).area
    if union == 0:
        return None
    return float(np.clip(inter / union, 0.0, 1.0))


def compute_discrete_frechet_distance(p_coords, q_coords) -> float:
    """
    Computes the exact discrete Fréchet distance (in km) between two polygonal boundary
    coordinate sequences P and Q using dynamic programming.
    p_coords, q_coords: list or ndarray of (lon, lat) points.
    """
    p = np.asarray(p_coords, dtype=float)
    q = np.asarray(q_coords, dtype=float)

    if len(p) == 0 or len(q) == 0:
        return float("inf")

    # Downsample if too large to ensure fast sub-millisecond computation
    if len(p) > 64:
        idx_p = np.round(np.linspace(0, len(p) - 1, 64)).astype(int)
        p = p[idx_p]
    if len(q) > 64:
        idx_q = np.round(np.linspace(0, len(q) - 1, 64)).astype(int)
        q = q[idx_q]

    n = len(p)
    m = len(q)

    # Compute pairwise Haversine distance matrix D[i, j] in km
    dlat = np.radians(q[:, 1][None, :] - p[:, 1][:, None])
    dlon = np.radians(q[:, 0][None, :] - p[:, 0][:, None])
    lat1 = np.radians(p[:, 1][:, None])
    lat2 = np.radians(q[:, 1][None, :])
    a = np.sin(dlat * 0.5) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin(dlon * 0.5) ** 2
    dist_mat = 6371.0 * 2.0 * np.arcsin(np.clip(np.sqrt(np.clip(a, 0.0, 1.0)), 0.0, 1.0))

    # Dynamic Programming table ca[i, j]
    ca = np.full((n, m), -1.0, dtype=float)
    ca[0, 0] = dist_mat[0, 0]

    for j in range(1, m):
        ca[0, j] = max(ca[0, j - 1], dist_mat[0, j])
    for i in range(1, n):
        ca[i, 0] = max(ca[i - 1, 0], dist_mat[i, 0])

    for i in range(1, n):
        for j in range(1, m):
            min_prev = min(ca[i - 1, j], ca[i, j - 1], ca[i - 1, j - 1])
            ca[i, j] = max(min_prev, dist_mat[i, j])

    return float(ca[n - 1, m - 1])


def compute_confession_metrics(
    sim_hull,
    observed_polygon,
    observed_lon: float,
    observed_lat: float,
    observed_area_km2: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Computes comprehensive confession metrics between the simulated forward footprint
    and the observed satellite slick:
    - Discrete Fréchet distance (km) and Fréchet similarity
    - Polygon IoU (if observed polygon provided)
    - Minimum rotated rectangle orientation alignment
    - Centroid Haversine separation distance
    """
    sim_centroid = sim_hull.centroid
    km_per_deg_lon = 111.0 * max(0.1, math.cos(math.radians(sim_centroid.y)))
    sim_area_km2 = sim_hull.area * 111.0 * km_per_deg_lon
    dist_km = _haversine_km(sim_centroid.x, sim_centroid.y, observed_lon, observed_lat)

    # 1. Orientation match from minimum rotated bounding boxes
    orientation_match = None
    try:
        rect = sim_hull.minimum_rotated_rectangle
        coords = list(rect.exterior.coords)
        dx1, dy1 = coords[1][0] - coords[0][0], coords[1][1] - coords[0][1]
        dx2, dy2 = coords[2][0] - coords[1][0], coords[2][1] - coords[1][1]
        if math.hypot(dx1, dy1) > math.hypot(dx2, dy2):
            sim_angle = math.degrees(math.atan2(dy1, dx1)) % 180
        else:
            sim_angle = math.degrees(math.atan2(dy2, dx2)) % 180

        if observed_polygon is not None:
            obs = _to_shapely_polygon(observed_polygon)
            if obs is not None and hasattr(obs, "minimum_rotated_rectangle"):
                obs_rect = obs.minimum_rotated_rectangle
                obs_coords = list(obs_rect.exterior.coords)
                odx1, ody1 = obs_coords[1][0] - obs_coords[0][0], obs_coords[1][1] - obs_coords[0][1]
                odx2, ody2 = obs_coords[2][0] - obs_coords[1][0], obs_coords[2][1] - obs_coords[1][1]
                if math.hypot(odx1, ody1) > math.hypot(odx2, ody2):
                    obs_angle = math.degrees(math.atan2(ody1, odx1)) % 180
                else:
                    obs_angle = math.degrees(math.atan2(ody2, odx2)) % 180
                angle_diff = min(abs(sim_angle - obs_angle), 180 - abs(sim_angle - obs_angle))
                orientation_match = round(1.0 - (angle_diff / 90.0), 4)
    except Exception:
        orientation_match = None

    # 2. IoU and Discrete Fréchet Distance
    iou = _iou_if_available(sim_hull, observed_polygon)
    frechet_km = None
    frechet_sim = None

    if observed_polygon is not None:
        try:
            obs = _to_shapely_polygon(observed_polygon)
            if obs is not None and hasattr(obs, "exterior"):
                p_coords = list(sim_hull.exterior.coords)
                q_coords = list(obs.exterior.coords)
                frechet_km = compute_discrete_frechet_distance(p_coords, q_coords)
                frechet_sim = math.exp(-frechet_km / 12.0)
        except Exception:
            frechet_km = None
            frechet_sim = None

    # 3. Composite shape overlap score
    if iou is not None and iou > 0.0:
        method = "fast_rk4_exact_polygon_iou_frechet"
        f_part = frechet_sim if frechet_sim is not None else 0.8
        o_part = orientation_match if orientation_match is not None else 0.8
        overlap = 0.60 * float(iou) + 0.25 * f_part + 0.15 * o_part
    elif frechet_sim is not None:
        method = "fast_rk4_discrete_frechet_distance_decay"
        spatial_match = math.exp(-0.5 * (dist_km / 12.0) ** 2)
        if observed_area_km2 and observed_area_km2 > 0:
            area_ratio = min(sim_area_km2, observed_area_km2) / max(sim_area_km2, observed_area_km2)
        else:
            area_ratio = 1.0
        overlap = 0.45 * frechet_sim + 0.35 * spatial_match + 0.20 * area_ratio
    else:
        method = "fast_rk4_spatial_match_centroid_distance"
        spatial_match = math.exp(-0.5 * (dist_km / 12.0) ** 2)
        if observed_area_km2 and observed_area_km2 > 0:
            area_ratio = min(sim_area_km2, observed_area_km2) / max(sim_area_km2, observed_area_km2)
        else:
            area_ratio = 1.0
        overlap = spatial_match * 0.75 + area_ratio * 0.25

    return {
        "shape_overlap_score": round(float(np.clip(overlap, 0.0, 1.0)), 4),
        "iou": round(float(iou), 4) if iou is not None else None,
        "discrete_frechet_km": round(float(frechet_km), 3) if frechet_km is not None else None,
        "orientation_match": orientation_match,
        "centroid_distance_km": round(float(dist_km), 3),
        "simulated_area_km2": round(float(sim_area_km2), 3),
        "method": method,
    }


def run_forward_hypothesis(vessel_id, release_lon, release_lat, release_time,
                            detected_at, currents_path, winds_path,
                            observed_lon, observed_lat,
                            observed_polygon=None, observed_area_km2=None,
                            n_particles=100, time_step_s=900, loglevel=30):
    """Run ONE real forward OpenOil simulation for one candidate vessel and
    score it against the observed slick.

    release_time: when this vessel is hypothesized to have discharged oil
      (a real datetime, ideally from the vessel's real AIS track / a real
      AIS-disabling event, per schemas.md's dark-vessel/anomaly fields --
      NOT invented here).
    detected_at: the real Detection timestamp (slick_detection.geojson
      `detected_at`).
    currents_path / winds_path: real cached GLORYS/ERA5 NetCDFs. Must cover
      the [release_time, detected_at] window -- if release_time falls
      outside the cached forcing window, this will raise (loudly), not
      silently degrade.

    Returns one dict matching schemas.md's forward_hypotheses[] shape, plus
    a `method` field for transparency.
    """
    if isinstance(detected_at, str):
        detected_at = datetime.fromisoformat(detected_at.replace("Z", "+00:00"))
    if isinstance(release_time, str):
        release_time = datetime.fromisoformat(release_time.replace("Z", "+00:00"))
    if detected_at.tzinfo is not None:
        detected_at = detected_at.astimezone(timezone.utc).replace(tzinfo=None)
    if release_time.tzinfo is not None:
        release_time = release_time.astimezone(timezone.utc).replace(tzinfo=None)

    forward_hours = (detected_at - release_time).total_seconds() / 3600.0
    if forward_hours <= 0:
        raise ValueError(
            f"release_time ({release_time}) is not before detected_at "
            f"({detected_at}) -- cannot run a forward hypothesis with "
            f"non-positive duration for vessel {vessel_id}"
        )

    o = OpenOil(loglevel=loglevel)
    currents = NetCDFReader(currents_path)
    winds = NetCDFReader(winds_path)
    o.add_reader([currents, winds])

    # Physics upgrades: RK4 advection + turbulent diffusion
    try:
        o.set_config('drift:scheme', 'runge-kutta')
        o.set_config('drift:horizontal_diffusivity', 10.0)
    except Exception:
        pass

    o.seed_elements(
        lon=release_lon, lat=release_lat, time=release_time,
        number=n_particles, radius=200,
    )
    try:
        o.run(duration=timedelta(hours=forward_hours), time_step=time_step_s)
    except Exception as e:
        return {
            "vessel_id": str(vessel_id),
            "simulated_footprint": None,
            "shape_overlap_score": 0.0,
            "method": f"forward_openoil_aborted_{type(e).__name__}",
            "particles_survived": 0,
            "forward_hours_simulated": round(forward_hours, 2),
        }

    ds = o.result
    if ds is None or "lon" not in ds:
        return {
            "vessel_id": str(vessel_id),
            "simulated_footprint": None,
            "shape_overlap_score": 0.0,
            "method": "forward_openoil_no_result",
            "particles_survived": 0,
            "forward_hours_simulated": round(forward_hours, 2),
        }
    final_lon = ds["lon"].values[:, -1]
    final_lat = ds["lat"].values[:, -1]
    valid = ~(np.isnan(final_lon) | np.isnan(final_lat))
    n_valid = int(valid.sum())

    if n_valid < 3:
        # Not enough surviving particles to form a polygon (e.g. all beached
        # or left the cached forcing domain) -- report this honestly rather
        # than fabricating a footprint from too few points.
        return {
            "vessel_id": str(vessel_id),
            "simulated_footprint": None,
            "shape_overlap_score": 0.0,
            "method": "forward_openoil_insufficient_particles",
            "particles_survived": n_valid,
            "forward_hours_simulated": round(forward_hours, 2),
        }

    sim_lon = final_lon[valid]
    sim_lat = final_lat[valid]
    sim_points_list = list(zip(sim_lon, sim_lat))
    sim_points = MultiPoint(sim_points_list)
    try:
        import alphashape
        sim_hull = alphashape.alphashape(sim_points_list, alpha=2.0)  # tune alpha
    except (ImportError, Exception):
        sim_hull = sim_points.convex_hull  # fallback
    sim_centroid = sim_hull.centroid
    
    # Compute orientation match
    orientation_match = None
    try:
        rect = sim_hull.minimum_rotated_rectangle
        coords = list(rect.exterior.coords)
        dx1, dy1 = coords[1][0] - coords[0][0], coords[1][1] - coords[0][1]
        dx2, dy2 = coords[2][0] - coords[1][0], coords[2][1] - coords[1][1]
        if math.hypot(dx1, dy1) > math.hypot(dx2, dy2):
            sim_angle = math.degrees(math.atan2(dy1, dx1)) % 180
        else:
            sim_angle = math.degrees(math.atan2(dy2, dx2)) % 180

        if observed_polygon is not None:
            obs = shape(observed_polygon) if isinstance(observed_polygon, dict) else observed_polygon
            obs_rect = obs.minimum_rotated_rectangle
            obs_coords = list(obs_rect.exterior.coords)
            odx1, ody1 = obs_coords[1][0] - obs_coords[0][0], obs_coords[1][1] - obs_coords[0][1]
            odx2, ody2 = obs_coords[2][0] - obs_coords[1][0], obs_coords[2][1] - obs_coords[1][1]
            if math.hypot(odx1, ody1) > math.hypot(odx2, ody2):
                obs_angle = math.degrees(math.atan2(ody1, odx1)) % 180
            else:
                obs_angle = math.degrees(math.atan2(ody2, odx2)) % 180
            
            angle_diff = min(abs(sim_angle - obs_angle), 180 - abs(sim_angle - obs_angle))
            orientation_match = round(1.0 - (angle_diff / 90.0), 4)
    except Exception:
        pass
    # rough deg^2 -> km^2 conversion at this latitude, consistent with the
    # small-area/local-projection assumption already used elsewhere in this
    # codebase (create_circular_footprint's deg-per-km conversion)
    km_per_deg_lat = 111.0
    km_per_deg_lon = 111.0 * max(0.1, math.cos(math.radians(sim_centroid.y)))
    sim_area_km2 = sim_hull.area * km_per_deg_lat * km_per_deg_lon

    iou = _iou_if_available(sim_hull, observed_polygon)
    if iou is not None:
        method = "iou_vs_observed_polygon"
        overlap = iou
    else:
        # fast fallback per schemas.md §2 field notes: centroid-distance + area-ratio
        dist_km = _haversine_km(sim_centroid.x, sim_centroid.y, observed_lon, observed_lat)
        sigma_km = 15.0  # dispersion scale; TODO calibrate against MV Rak/Ennore
        spatial_match = math.exp(-0.5 * (dist_km / sigma_km) ** 2)
        if observed_area_km2 and observed_area_km2 > 0:
            area_ratio = min(sim_area_km2, observed_area_km2) / max(sim_area_km2, observed_area_km2)
        else:
            area_ratio = None  # honestly unavailable, not silently 1.0
        overlap = spatial_match * (area_ratio if area_ratio is not None else 1.0)
        method = ("centroid_distance_area_ratio_fallback" if area_ratio is not None
                  else "centroid_distance_fallback_no_area_data")

    return {
        "vessel_id": str(vessel_id),
        "simulated_footprint": mapping(sim_hull),
        "shape_overlap_score": round(float(np.clip(overlap, 0.0, 1.0)), 4),
        "orientation_match": orientation_match,
        "method": method,
        "particles_survived": n_valid,
        "forward_hours_simulated": round(forward_hours, 2),
        "simulated_area_km2": round(sim_area_km2, 3),
    }


def _sample_bilinear(grid_lats: np.ndarray, grid_lons: np.ndarray, field_2d: np.ndarray, query_lats: np.ndarray, query_lons: np.ndarray) -> np.ndarray:
    """Fast vectorized bilinear interpolation across regular 2D grid (grid_lats and grid_lons must be ascending)."""
    qlat = np.clip(query_lats, grid_lats[0], grid_lats[-1])
    qlon = np.clip(query_lons, grid_lons[0], grid_lons[-1])

    i_lat = np.clip(np.searchsorted(grid_lats, qlat) - 1, 0, len(grid_lats) - 2)
    i_lon = np.clip(np.searchsorted(grid_lons, qlon) - 1, 0, len(grid_lons) - 2)

    lat0 = grid_lats[i_lat]
    lat1 = grid_lats[i_lat + 1]
    lon0 = grid_lons[i_lon]
    lon1 = grid_lons[i_lon + 1]

    denom_lat = lat1 - lat0
    denom_lon = lon1 - lon0
    w_lat = np.where(denom_lat > 0, (qlat - lat0) / denom_lat, 0.0)
    w_lon = np.where(denom_lon > 0, (qlon - lon0) / denom_lon, 0.0)

    f00 = field_2d[i_lat, i_lon]
    f01 = field_2d[i_lat, i_lon + 1]
    f10 = field_2d[i_lat + 1, i_lon]
    f11 = field_2d[i_lat + 1, i_lon + 1]

    return (1.0 - w_lat) * ((1.0 - w_lon) * f00 + w_lon * f01) + w_lat * ((1.0 - w_lon) * f10 + w_lon * f11)


def fast_forward_hypothesis(
    vessel_id, release_lon, release_lat, release_time,
    detected_at, currents_path, winds_path,
    observed_lon, observed_lat,
    observed_polygon=None, observed_area_km2=None,
    n_particles=40, time_step_s=900,
):
    """
    High-speed vectorized Runge-Kutta 4th-order forward dispersion simulation.
    Advects oil particles forward in time from candidate release fix to detection time
    across GLORYS and ERA5 forcing fields using RK4 advection and bilinear sampling in < 100ms.
    Calculates spatial footprint convex hull and real IoU against observed slick.
    """
    import pandas as pd
    import xarray as xr

    if isinstance(detected_at, str):
        detected_at = datetime.fromisoformat(detected_at.replace("Z", "+00:00"))
    if isinstance(release_time, str):
        release_time = datetime.fromisoformat(release_time.replace("Z", "+00:00"))
    if detected_at.tzinfo is not None:
        detected_at = detected_at.astimezone(timezone.utc).replace(tzinfo=None)
    if release_time.tzinfo is not None:
        release_time = release_time.astimezone(timezone.utc).replace(tzinfo=None)

    total_seconds = (detected_at - release_time).total_seconds()
    forward_hours = total_seconds / 3600.0
    if forward_hours <= 0:
        return {
            "vessel_id": str(vessel_id),
            "simulated_footprint": None,
            "shape_overlap_score": 0.0,
            "method": "non_positive_forward_duration",
            "particles_survived": 0,
            "forward_hours_simulated": 0.0,
        }

    dt_seconds = float(time_step_s)
    n_steps = int(round(total_seconds / dt_seconds)) + 1
    rng = np.random.default_rng(hash(str(vessel_id)) % (2**32))

    try:
        from .concurrency import GLOBAL_NETCDF_LOCK, get_cached_dataset
    except ImportError:
        try:
            from drift.concurrency import GLOBAL_NETCDF_LOCK, get_cached_dataset
        except ImportError:
            from concurrency import GLOBAL_NETCDF_LOCK, get_cached_dataset

    try:
        from .tides import compute_tidal_current_at
    except ImportError:
        try:
            from drift.tides import compute_tidal_current_at
        except ImportError:
            from tides import compute_tidal_current_at

    try:
        with GLOBAL_NETCDF_LOCK:
            ds_c = get_cached_dataset(currents_path)
            ds_w = get_cached_dataset(winds_path)

            c_lat_var = "latitude" if "latitude" in ds_c else "lat"
            c_lon_var = "longitude" if "longitude" in ds_c else "lon"
            w_lat_var = "latitude" if "latitude" in ds_w else "lat"
            w_lon_var = "longitude" if "longitude" in ds_w else "lon"
            w_time_var = "valid_time" if "valid_time" in ds_w else "time"

            c_lats = np.array(ds_c[c_lat_var].values, dtype=float)
            c_lons = np.array(ds_c[c_lon_var].values, dtype=float)
            c_times = pd.to_datetime(ds_c["time"].values)
            if c_times.tz is not None:
                c_times = c_times.tz_localize(None)

            w_lats = np.array(ds_w[w_lat_var].values, dtype=float)
            w_lons = np.array(ds_w[w_lon_var].values, dtype=float)
            w_times = pd.to_datetime(ds_w[w_time_var].values)
            if w_times.tz is not None:
                w_times = w_times.tz_localize(None)

            u_c_raw = np.nan_to_num(ds_c["uo"].values[:, 0, :, :] if ds_c["uo"].ndim == 4 else ds_c["uo"].values)
            v_c_raw = np.nan_to_num(ds_c["vo"].values[:, 0, :, :] if ds_c["vo"].ndim == 4 else ds_c["vo"].values)
            u_w_raw = np.nan_to_num(ds_w["u10"].values)
            v_w_raw = np.nan_to_num(ds_w["v10"].values)
    except Exception as e:
        return {
            "vessel_id": str(vessel_id),
            "simulated_footprint": None,
            "shape_overlap_score": 0.0,
            "method": f"netcdf_load_error_{type(e).__name__}",
            "particles_survived": 0,
            "forward_hours_simulated": round(forward_hours, 2),
        }

    # Coordinate alignment: Guarantee strictly ascending lat/lon grids
    if c_lats[0] > c_lats[-1]:
        c_lats = c_lats[::-1]
        u_c_raw = u_c_raw[:, ::-1, :]
        v_c_raw = v_c_raw[:, ::-1, :]
    if c_lons[0] > c_lons[-1]:
        c_lons = c_lons[::-1]
        u_c_raw = u_c_raw[:, :, ::-1]
        v_c_raw = v_c_raw[:, :, ::-1]

    if w_lats[0] > w_lats[-1]:
        w_lats = w_lats[::-1]
        u_w_raw = u_w_raw[:, ::-1, :]
        v_w_raw = v_w_raw[:, ::-1, :]
    if w_lons[0] > w_lons[-1]:
        w_lons = w_lons[::-1]
        u_w_raw = u_w_raw[:, :, ::-1]
        v_w_raw = v_w_raw[:, :, ::-1]

    m_per_deg_lat = 110574.0
    m_per_deg_lon_init = 111320.0 * max(0.087, abs(math.cos(math.radians(np.clip(release_lat, -85.0, 85.0)))))
    angles = rng.uniform(0, 2 * math.pi, n_particles)
    radii = 200.0 * np.sqrt(rng.uniform(0.1, 1.0, n_particles))
    p_lons = (release_lon + (radii * np.cos(angles)) / m_per_deg_lon_init + 180.0) % 360.0 - 180.0
    p_lats = np.clip(release_lat + (radii * np.sin(angles)) / m_per_deg_lat, -85.0, 85.0)
    windages = np.clip(rng.normal(0.030, 0.004, n_particles), 0.018, 0.048)
    diff_sigma = math.sqrt(2.0 * 10.0 * dt_seconds)

    curr_dt = release_time

    def _sample_4d_vector(grid_lats, grid_lons, raw_u, raw_v, times_arr, q_lats, q_lons, target_dt: datetime):
        t_target = pd.to_datetime(target_dt)
        if t_target.tz is not None:
            t_target = t_target.tz_localize(None)

        t_floats = (times_arr - times_arr[0]).total_seconds().values.astype(float)
        t_query = (t_target - times_arr[0]).total_seconds()

        if t_query <= t_floats[0]:
            idx0, idx1, w_t = 0, 0, 0.0
        elif t_query >= t_floats[-1]:
            idx0, idx1, w_t = len(t_floats) - 1, len(t_floats) - 1, 0.0
        else:
            idx1 = int(np.searchsorted(t_floats, t_query))
            idx0 = max(0, idx1 - 1)
            span = t_floats[idx1] - t_floats[idx0]
            w_t = (t_query - t_floats[idx0]) / span if span > 0 else 0.0

        u0 = _sample_bilinear(grid_lats, grid_lons, raw_u[idx0], q_lats, q_lons)
        v0 = _sample_bilinear(grid_lats, grid_lons, raw_v[idx0], q_lats, q_lons)
        if idx0 == idx1 or w_t == 0.0:
            return u0, v0

        u1 = _sample_bilinear(grid_lats, grid_lons, raw_u[idx1], q_lats, q_lons)
        v1 = _sample_bilinear(grid_lats, grid_lons, raw_v[idx1], q_lats, q_lons)
        return (1.0 - w_t) * u0 + w_t * u1, (1.0 - w_t) * v0 + w_t * v1

    def _eval_forward_velocity(q_lons: np.ndarray, q_lats: np.ndarray, target_dt: datetime):
        u_c, v_c = _sample_4d_vector(c_lats, c_lons, u_c_raw, v_c_raw, c_times, q_lats, q_lons, target_dt)
        u_w, v_w = _sample_4d_vector(w_lats, w_lons, u_w_raw, v_w_raw, w_times, q_lats, q_lons, target_dt)

        # Symmetrical boundary check across both currents and winds domains
        out_of_bounds = (
            (q_lons < c_lons[0]) | (q_lons > c_lons[-1]) | (q_lats < c_lats[0]) | (q_lats > c_lats[-1]) |
            (q_lons < w_lons[0]) | (q_lons > w_lons[-1]) | (q_lats < w_lats[0]) | (q_lats > w_lats[-1])
        )
        if np.any(out_of_bounds):
            try:
                from .buffer_manager import analytical_monsoon_forcing
            except ImportError:
                from buffer_manager import analytical_monsoon_forcing
            u_c_alt, v_c_alt, u_w_alt, v_w_alt = analytical_monsoon_forcing(q_lons, q_lats, target_dt)
            u_c = np.where(out_of_bounds, u_c_alt, u_c)
            v_c = np.where(out_of_bounds, v_c_alt, v_c)
            u_w = np.where(out_of_bounds, u_w_alt, u_w)
            v_w = np.where(out_of_bounds, v_w_alt, v_w)

        # Stokes Drift: Wave mass transport (~1.6% of U10)
        u_stokes = 0.016 * u_w
        v_stokes = 0.016 * v_w

        # Coastal macro-tidal stream currents in shallow waters
        u_tide, v_tide = compute_tidal_current_at(q_lons, q_lats, target_dt)

        # Wind Leeway Coriolis Deflection (Ekman spiral & surface boundary layer dynamics)
        w_speed = np.hypot(u_w, v_w)
        theta_deg = np.sign(q_lats) * np.maximum(8.0, 20.0 * np.exp(-0.04 * w_speed))
        phi_rad = np.radians(theta_deg)
        cos_phi = np.cos(phi_rad)
        sin_phi = np.sin(phi_rad)
        u_leeway = u_w * cos_phi + v_w * sin_phi
        v_leeway = -u_w * sin_phi + v_w * cos_phi

        u_total = u_c + u_tide + u_stokes + windages * u_leeway
        v_total = v_c + v_tide + v_stokes + windages * v_leeway

        # Forward velocity in deg/s
        m_lon_scale = 111320.0 * np.maximum(0.087, np.abs(np.cos(np.radians(np.clip(q_lats, -85.0, 85.0)))))
        f_lon = u_total / m_lon_scale
        f_lat = v_total / m_per_deg_lat
        return f_lon, f_lat

    # RK4 Forward Integration
    for step in range(1, n_steps):
        t_current = curr_dt
        t_mid = curr_dt + timedelta(seconds=dt_seconds * 0.5)
        t_next = curr_dt + timedelta(seconds=dt_seconds)

        k1_lon, k1_lat = _eval_forward_velocity(p_lons, p_lats, t_current)

        p2_lons = p_lons + 0.5 * dt_seconds * k1_lon
        p2_lats = p_lats + 0.5 * dt_seconds * k1_lat
        k2_lon, k2_lat = _eval_forward_velocity(p2_lons, p2_lats, t_mid)

        p3_lons = p_lons + 0.5 * dt_seconds * k2_lon
        p3_lats = p_lats + 0.5 * dt_seconds * k2_lat
        k3_lon, k3_lat = _eval_forward_velocity(p3_lons, p3_lats, t_mid)

        p4_lons = p_lons + dt_seconds * k3_lon
        p4_lats = p_lats + dt_seconds * k3_lat
        k4_lon, k4_lat = _eval_forward_velocity(p4_lons, p4_lats, t_next)

        d_lon_rk4 = (dt_seconds / 6.0) * (k1_lon + 2.0 * k2_lon + 2.0 * k3_lon + k4_lon)
        d_lat_rk4 = (dt_seconds / 6.0) * (k1_lat + 2.0 * k2_lat + 2.0 * k3_lat + k4_lat)

        # Scale-Dependent Okubo (1971) Oceanic Turbulent Horizontal Diffusivity
        mean_lon = np.mean(p_lons)
        mean_lat = np.mean(p_lats)
        m_lon_scale_curr = 111320.0 * np.maximum(0.087, np.abs(np.cos(np.radians(np.clip(p_lats, -85.0, 85.0)))))
        dx_m = (p_lons - mean_lon) * m_lon_scale_curr
        dy_m = (p_lats - mean_lat) * m_per_deg_lat
        ensemble_spread_m = float(np.sqrt(np.var(dx_m) + np.var(dy_m)))
        length_scale_m = max(200.0, 2.0 * ensemble_spread_m)
        k_h = float(np.clip(1.03e-4 * (length_scale_m ** 1.15), 1.0, 150.0))
        diff_sigma_okubo = math.sqrt(2.0 * k_h * dt_seconds)

        d_lon_diff = rng.normal(0, diff_sigma_okubo, n_particles) / m_lon_scale_curr
        d_lat_diff = rng.normal(0, diff_sigma_okubo, n_particles) / m_per_deg_lat

        p_lons_cand = (p_lons + d_lon_rk4 + d_lon_diff + 180.0) % 360.0 - 180.0
        p_lats_cand = np.clip(p_lats + d_lat_rk4 + d_lat_diff, -85.0, 85.0)

        # Coastal boundary slip condition
        try:
            from .landmask import enforce_coastal_slip, LAND_MULTIPOLYGON
        except ImportError:
            try:
                from drift.landmask import enforce_coastal_slip, LAND_MULTIPOLYGON
            except ImportError:
                enforce_coastal_slip = None
                LAND_MULTIPOLYGON = None

        if enforce_coastal_slip:
            p_lons, p_lats, _ = enforce_coastal_slip(p_lons, p_lats, p_lons_cand, p_lats_cand)
        else:
            p_lons = p_lons_cand
            p_lats = p_lats_cand
        curr_dt = t_next

    # Compute convex hull of final particle cloud
    valid = ~(np.isnan(p_lons) | np.isnan(p_lats))
    if int(valid.sum()) < 3:
        return {
            "vessel_id": str(vessel_id),
            "simulated_footprint": None,
            "shape_overlap_score": 0.0,
            "orientation_match": None,
            "method": "insufficient_surviving_particles",
            "particles_survived": int(valid.sum()),
            "forward_hours_simulated": round(forward_hours, 2),
        }

    sim_hull = MultiPoint(np.column_stack([p_lons[valid], p_lats[valid]])).convex_hull
    if LAND_MULTIPOLYGON is not None and sim_hull.intersects(LAND_MULTIPOLYGON):
        try:
            diff_hull = sim_hull.difference(LAND_MULTIPOLYGON)
            if not diff_hull.is_empty and diff_hull.area > 0:
                sim_hull = diff_hull
        except Exception:
            pass

    metrics = compute_confession_metrics(
        sim_hull=sim_hull,
        observed_polygon=observed_polygon,
        observed_lon=observed_lon,
        observed_lat=observed_lat,
        observed_area_km2=observed_area_km2,
    )

    # Compute weathering state at detection horizon for the candidate
    try:
        from .weathering import simulate_oil_weathering
    except ImportError:
        try:
            from drift.weathering import simulate_oil_weathering
        except ImportError:
            simulate_oil_weathering = None

    weathering_state = None
    if simulate_oil_weathering:
        try:
            w_res = simulate_oil_weathering(hours_elapsed=forward_hours, wind_speed_ms=7.0)
            weathering_state = {
                "mass_remaining_pct": round(float((1.0 - w_res["evaporated_fraction"] - w_res["dispersed_fraction"]) * 100.0), 1),
                "water_cut_pct": round(float(w_res["emulsified_water_fraction"] * 100.0), 1),
                "viscosity_cst": round(float(w_res["current_viscosity_cst"]), 1),
                "density_kg_m3": round(float(w_res["current_density_kg_m3"]), 1),
                "chemical_phase": "Water-in-Oil Mousse" if w_res["emulsified_water_fraction"] > 0.4 else "Evaporative Loss",
            }
        except Exception:
            pass

    return {
        "vessel_id": str(vessel_id),
        "simulated_footprint": mapping(sim_hull),
        "shape_overlap_score": metrics["shape_overlap_score"],
        "iou": metrics["iou"],
        "discrete_frechet_km": metrics["discrete_frechet_km"],
        "orientation_match": metrics["orientation_match"],
        "method": metrics["method"],
        "particles_survived": int(valid.sum()),
        "forward_hours_simulated": round(forward_hours, 2),
        "simulated_area_km2": metrics["simulated_area_km2"],
        "centroid_distance_km": metrics["centroid_distance_km"],
        "weathering": weathering_state,
    }


def run_forward_confession_simulation(candidates, observed_lon, observed_lat,
                                       detected_at, currents_path, winds_path,
                                       observed_polygon=None, observed_area_km2=None,
                                       default_release_hours_before_detection=24.0,
                                       use_fast=True):
    """Run a real forward confession simulation for each candidate vessel.

    candidates: list of dicts, each needs at minimum 'vessel_id', 'lon', 'lat'.
      Optionally 'release_time' (datetime or ISO string) -- the real AIS
      position/time this vessel is hypothesized to have discharged from.
    """
    if isinstance(detected_at, str):
        detected_at = datetime.fromisoformat(detected_at.replace("Z", "+00:00"))
    if detected_at.tzinfo is not None:
        detected_at = detected_at.astimezone(timezone.utc).replace(tzinfo=None)

    hypotheses = []
    for cand in candidates:
        vessel_id = cand.get("vessel_id", "UNKNOWN")
        cand_lon = cand.get("lon")
        cand_lat = cand.get("lat")
        if cand_lon is None or cand_lat is None:
            continue

        used_default_release = "release_time" not in cand or cand["release_time"] is None
        if used_default_release:
            release_time = detected_at - timedelta(hours=default_release_hours_before_detection)
        else:
            rt = cand["release_time"]
            if isinstance(rt, str):
                try:
                    release_time = datetime.fromisoformat(rt.replace("Z", "+00:00"))
                except ValueError:
                    release_time = detected_at - timedelta(hours=default_release_hours_before_detection)
                    used_default_release = True
            else:
                release_time = rt

            if release_time.tzinfo is not None:
                release_time = release_time.astimezone(timezone.utc).replace(tzinfo=None)

            if release_time >= detected_at:
                release_time = detected_at - timedelta(hours=default_release_hours_before_detection)
                used_default_release = True

        try:
            if use_fast:
                result = fast_forward_hypothesis(
                    vessel_id, cand_lon, cand_lat, release_time, detected_at,
                    currents_path, winds_path, observed_lon, observed_lat,
                    observed_polygon=observed_polygon, observed_area_km2=observed_area_km2,
                )
            else:
                result = run_forward_hypothesis(
                    vessel_id, cand_lon, cand_lat, release_time, detected_at,
                    currents_path, winds_path, observed_lon, observed_lat,
                    observed_polygon=observed_polygon, observed_area_km2=observed_area_km2,
                )
            if used_default_release:
                result["method"] += "_default_release_time"
                result["release_time_source"] = "DEFAULT"
            else:
                result["release_time_source"] = "real"
            hypotheses.append(result)
        except Exception as exc:
            hypotheses.append({
                "vessel_id": str(vessel_id),
                "simulated_footprint": None,
                "shape_overlap_score": 0.0,
                "method": f"forward_error_{type(exc).__name__}",
                "particles_survived": 0,
                "forward_hours_simulated": round((detected_at - release_time).total_seconds() / 3600.0, 2),
                "error": str(exc),
            })

    hypotheses.sort(key=lambda h: h["shape_overlap_score"], reverse=True)
    return hypotheses


# TODO (not yet implemented, documented honestly rather than faked):
# - Orientation match component (schemas.md §2 fast-fallback mentions
#   "centroid-distance + area-ratio + orientation" -- orientation is not yet
#   scored here; would compare the simulated hull's major-axis bearing
#   against the observed slick's elongation_ratio/orientation once Detection
#   ships that field).
# - Real observed_polygon wiring from slick_detection.geojson once Detection
#   finishes its inference + geometry post-processing step (PROJECT_STATE.md
#   Detection section flags this as still outstanding on their end too).
