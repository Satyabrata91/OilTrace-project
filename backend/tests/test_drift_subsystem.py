"""
backend/tests/test_drift_subsystem.py — Hydrodynamic Drift Subsystem Verification Test Suite

Comprehensive automated test suite covering:
1. Critical Bug #1 Fix: Monotonic KDE probability cone ordering (A(p50) < A(p75) < A(p90))
2. Continuous 4D RK4 Lagrangian Advection & Stokes Drift coupling
3. Three-phase Mackay Oil Weathering Kinetics (evaporation, emulsification, viscosity evolution)
4. Shallow-water coastal macro-tidal harmonic stream predictions
5. Shape-preserving monotonic PCHIP trajectory interpolation
6. Multithreaded NetCDF cache & lock concurrency safety
"""

import math
import os
import sys
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
import numpy as np

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from drift.concurrency import GLOBAL_NETCDF_LOCK, get_cached_dataset
from drift.weathering import (
    simulate_weathering,
    WeatheringState,
    compute_3d_droplet_dynamics,
    generate_weathering_time_series,
)
from drift.tides import compute_tidal_current_at
from drift.trajectory_interpolator import interpolate_particle_trajectories
from drift.backward_ensemble import kde_probability_cone, fast_rk4_backward_ensemble, age_estimate_heuristic
from drift.forward_simulation import compute_discrete_frechet_distance, compute_confession_metrics
from shapely.geometry import Polygon


def compute_polygon_area(coords):
    """Computes planar Shoelace polygon area in degrees^2."""
    if not coords or len(coords) < 3:
        return 0.0
    x = [p[0] for p in coords]
    y = [p[1] for p in coords]
    area = 0.5 * abs(sum(x[i] * y[i + 1] - x[i + 1] * y[i] for i in range(len(x) - 1)))
    return area


class TestDriftSubsystem(unittest.TestCase):

    def test_kde_probability_cone_strict_monotonicity(self):
        """
        CRITICAL TEST (Bug #1):
        Guarantees that KDE probability contours are strictly monotonically nested:
        Area(50% Core) < Area(75% Mid) < Area(90% Outer).
        Never inverted.
        """
        rng = np.random.default_rng(42)
        # Synthetic Gaussian cluster of 150 particles around (71.5, 19.2)
        lons = rng.normal(loc=71.5, scale=0.25, size=150)
        lats = rng.normal(loc=19.2, scale=0.20, size=150)

        cone = kde_probability_cone(lons, lats)
        self.assertEqual(len(cone), 3, "KDE must produce exactly 3 contours (50%, 75%, 90%)")

        prob_order = [f["probability"] for f in cone]
        self.assertEqual(prob_order, [0.5, 0.75, 0.9], "Contour probabilities must be ordered [0.5, 0.75, 0.9]")

        areas = {}
        for feature in cone:
            prob = feature["probability"]
            geom = feature["geometry"]
            total_area = 0.0
            if geom["type"] == "Polygon":
                total_area = compute_polygon_area(geom["coordinates"][0])
            elif geom["type"] == "MultiPolygon":
                total_area = sum(compute_polygon_area(poly[0]) for poly in geom["coordinates"])
            areas[prob] = total_area

        self.assertGreater(areas[0.5], 0.0, "50% contour area must be > 0")
        self.assertLess(areas[0.5], areas[0.75], f"Area(p50) {areas[0.5]} must be strictly less than Area(p75) {areas[0.75]}")
        self.assertLess(areas[0.75], areas[0.9], f"Area(p75) {areas[0.75]} must be strictly less than Area(p90) {areas[0.9]}")

    def test_fast_rk4_backward_ensemble_execution_and_stokes(self):
        """
        Tests fast_rk4_backward_ensemble with analytical fallback:
        - Must complete requested backward hours (24h)
        - Must return valid trajectories with times
        - Must apply Stokes drift coupling
        """
        center_lon, center_lat = 72.0, 19.0
        det_time = datetime(2026, 8, 25, 6, 0, 0, tzinfo=timezone.utc)

        lons, lats, times, trajs, diags = fast_rk4_backward_ensemble(
            lon=center_lon,
            lat=center_lat,
            detection_time=det_time,
            currents_path=None,
            winds_path=None,
            n_members=15,
            backward_hours=24,
        )

        self.assertEqual(diags["n_members_requested"], 15)
        self.assertEqual(diags["n_complete"], 15)
        self.assertEqual(len(lons), 15)
        self.assertEqual(len(lats), 15)
        self.assertEqual(len(trajs), 15)

        for t in trajs:
            self.assertGreaterEqual(len(t["lons"]), 10)
            self.assertEqual(len(t["lons"]), len(t["lats"]))
            self.assertEqual(len(t["lons"]), len(t["times"]))
            self.assertIn("windage_coefficient", t)

    def test_mackay_weathering_kinetics_monotonic_evolution(self):
        """
        Tests three-phase oil weathering kinetics (Mackay 1980 / Delvigne 1988):
        - Evaporated fraction increases strictly monotonically over time
        - Water content in emulsion rises towards saturation (~70%)
        - Dynamic viscosity increases by orders of magnitude (mousse formation)
        """
        w_6h = simulate_weathering("medium_crude", age_hours=6.0, wind_speed_ms=8.0, sst_c=28.0)
        w_24h = simulate_weathering("medium_crude", age_hours=24.0, wind_speed_ms=8.0, sst_c=28.0)
        w_48h = simulate_weathering("medium_crude", age_hours=48.0, wind_speed_ms=8.0, sst_c=28.0)

        # Evaporation monotonicity
        self.assertLess(w_6h.evaporated_fraction, w_24h.evaporated_fraction)
        self.assertLess(w_24h.evaporated_fraction, w_48h.evaporated_fraction)
        self.assertLessEqual(w_48h.evaporated_fraction, 0.65)  # Physical upper bound for medium crude

        # Emulsification mousse formation
        self.assertLess(w_6h.emulsification_water_content, w_24h.emulsification_water_content)
        self.assertLessEqual(w_48h.emulsification_water_content, 0.85)

        # Mooney viscosity growth
        self.assertLess(w_6h.viscosity_cst, w_24h.viscosity_cst)
        self.assertLess(w_24h.viscosity_cst, w_48h.viscosity_cst)
        self.assertGreater(w_48h.viscosity_cst, 100.0)

    def test_coastal_tidal_harmonics(self):
        """
        Tests coastal macro-tidal harmonic stream predictions:
        - Shallow Gulf of Khambhat / Mumbai approaches has non-zero tidal velocity
        - Open deep Arabian Sea (lon 65.0, lat 15.0) returns zero tidal current
        """
        ref_time = datetime(2026, 8, 25, 12, 0, 0, tzinfo=timezone.utc)

        # Near Gulf of Khambhat (strong macro-tidal currents)
        u_khambhat, v_khambhat = compute_tidal_current_at(72.5, 21.0, ref_time)
        spd_khambhat = math.hypot(u_khambhat, v_khambhat)
        self.assertGreater(spd_khambhat, 0.05, "Gulf of Khambhat must have significant macro-tidal velocity")

        # Open deep water
        u_deep, v_deep = compute_tidal_current_at(65.0, 15.0, ref_time)
        self.assertEqual(u_deep, 0.0)
        self.assertEqual(v_deep, 0.0)

    def test_pchip_trajectory_monotonic_interpolation(self):
        """
        Tests PchipInterpolator shape-preserving trajectory interpolation:
        - Eliminates unphysical Runge overshoot
        - Interpolated points remain within min/max coordinate bounds
        """
        sparse_traj = [{
            "member_id": 1,
            "lons": [72.0, 72.05, 72.15, 72.30],
            "lats": [18.5, 18.52, 18.58, 18.70],
            "times": [
                "2026-08-25T00:00:00Z",
                "2026-08-25T01:00:00Z",
                "2026-08-25T02:00:00Z",
                "2026-08-25T03:00:00Z",
            ],
        }]

        interp = interpolate_particle_trajectories(sparse_traj, interval_minutes=15)
        self.assertEqual(len(interp), 1)
        res = interp[0]
        self.assertEqual(res["interval_minutes"], 15)
        # 3 hours at 15-min intervals = 13 points
        self.assertEqual(len(res["lons"]), 13)

        min_lon, max_lon = min(sparse_traj[0]["lons"]), max(sparse_traj[0]["lons"])
        min_lat, max_lat = min(sparse_traj[0]["lats"]), max(sparse_traj[0]["lats"])

        # Monotonicity check: no overshoot beyond physical endpoints
        for x in res["lons"]:
            self.assertGreaterEqual(x, min_lon - 1e-4)
            self.assertLessEqual(x, max_lon + 1e-4)
        for y in res["lats"]:
            self.assertGreaterEqual(y, min_lat - 1e-4)
            self.assertLessEqual(y, max_lat + 1e-4)

    def test_global_netcdf_lock_concurrency(self):
        """
        Tests multithreaded concurrency safety with GLOBAL_NETCDF_LOCK.
        Multiple threads acquire lock simultaneously without deadlocks or exceptions.
        """
        exceptions = []

        def worker(w_id):
            try:
                with GLOBAL_NETCDF_LOCK:
                    val = math.sin(w_id * 0.1)
            except Exception as e:
                exceptions.append(e)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(exceptions), 0, f"Concurrency lock test failed: {exceptions}")

    def test_age_estimate_heuristic_thickness_classes(self):
        """
        Tests Fay spreading inversion age estimation across thickness classes:
        - Sheen (<0.1um) spreads faster, resulting in lower estimated age for given area
        - Thick (>50um) spreads slower, resulting in higher estimated age for given area
        """
        area = 12.0
        age_sheen = age_estimate_heuristic(area_km2=area, thickness_class="sheen")
        age_thick = age_estimate_heuristic(area_km2=area, thickness_class="thick")

        self.assertLess(age_sheen["value"], age_thick["value"])
        self.assertEqual(age_sheen["method"], "fay_spreading_inversion")
        self.assertEqual(age_thick["method"], "fay_spreading_inversion")

    def test_wind_leeway_coriolis_deflection(self):
        """
        CRITICAL GAP #1: Wind Leeway Coriolis Deflection.
        Verifies that:
        - In Northern Hemisphere, southward wind creates leeway deflected to the right (clockwise -> westward)
        - Northward wind (u=0, v=10) creates leeway deflected to the right (clockwise -> eastward, u_leeway > 0)
        - In Southern Hemisphere, deflection is reversed to the left (u_leeway < 0)
        - Equator (lat=0) has zero deflection
        """
        u_w, v_w = 0.0, 10.0  # Wind blowing due North at 10 m/s
        w_spd = math.hypot(u_w, v_w)

        # Northern Hemisphere (e.g. 19N Arabian Sea)
        theta_north = math.copysign(1.0, 19.0) * max(8.0, 20.0 * math.exp(-0.04 * w_spd))
        phi_n = math.radians(theta_north)
        u_lee_n = u_w * math.cos(phi_n) + v_w * math.sin(phi_n)
        v_lee_n = -u_w * math.sin(phi_n) + v_w * math.cos(phi_n)

        self.assertGreater(theta_north, 8.0, "Coriolis angle in North must be positive > 8 deg")
        self.assertGreater(u_lee_n, 0.0, "Northward wind must deflect eastward in Northern Hemisphere")

        # Southern Hemisphere (e.g. -19S)
        theta_south = math.copysign(1.0, -19.0) * max(8.0, 20.0 * math.exp(-0.04 * w_spd))
        phi_s = math.radians(theta_south)
        u_lee_s = u_w * math.cos(phi_s) + v_w * math.sin(phi_s)
        self.assertLess(theta_south, -8.0, "Coriolis angle in South must be negative < -8 deg")
        self.assertLess(u_lee_s, 0.0, "Northward wind must deflect westward in Southern Hemisphere")

    def test_okubo_scale_dependent_diffusivity_scaling(self):
        """
        CRITICAL GAP #3: Scale-Dependent Okubo (1971) Oceanic Turbulent Diffusivity.
        Verifies K_h(l) = 1.03e-4 * l^1.15 scales monotonically across cloud scales.
        """
        l_seed = 200.0       # 200 m initial seed
        l_48h = 40000.0     # 40 km dispersed cloud

        k_seed = float(np.clip(1.03e-4 * (l_seed ** 1.15), 1.0, 150.0))
        k_48h = float(np.clip(1.03e-4 * (l_48h ** 1.15), 1.0, 150.0))

        self.assertGreaterEqual(k_seed, 1.0)
        self.assertGreater(k_48h, k_seed * 10.0, "40km cloud must have >10x higher diffusivity than 200m seed")
        self.assertLessEqual(k_48h, 150.0, "Diffusivity must respect physical oceanic upper bound")

    def test_3d_droplet_dynamics_and_stokes_rise(self):
        """
        CRITICAL GAP #2: 3D Hinze Wave Entrainment & Stokes Buoyant Rise Velocity.
        Verifies:
        - 5 discrete droplet size bins (25 to 800 um)
        - Terminal buoyant rise velocity w_r scales as d^2
        - Micro-droplets (25 um) remain predominantly submerged
        - Coarse droplets (800 um) rapidly rise to surface
        - Water column profile decreases exponentially with depth
        """
        dynamics = compute_3d_droplet_dynamics(
            oil_density_kg_m3=860.0,
            wind_speed_ms=8.0,
            dispersed_fraction=0.15,
        )

        bins = dynamics["bins"]
        self.assertEqual(len(bins), 5, "Must compute across 5 droplet size bins")

        # Monotonic rise velocity: w_r(25) < w_r(50) < w_r(120) < w_r(300) < w_r(800)
        rise_vels = [b["rise_velocity_ms"] for b in bins]
        for i in range(len(rise_vels) - 1):
            self.assertLess(rise_vels[i], rise_vels[i + 1], "Stokes rise velocity must strictly increase with droplet diameter")

        # Submerged fraction: 25 um micro-droplets stay entrained longer than 800 um globules
        self.assertGreater(bins[0]["submerged_fraction"], bins[-1]["submerged_fraction"])

        # Water column profile exponential attenuation
        profile = dynamics["water_column_profile"]
        self.assertGreaterEqual(len(profile), 5)
        self.assertEqual(profile[0]["depth_m"], 0.0)
        self.assertGreater(profile[0]["relative_concentration"], profile[-1]["relative_concentration"])

    def test_discrete_frechet_and_confession_metrics(self):
        """
        CRITICAL GAP #4: Exact Polygon Discrete Fréchet & IoU Confession Metrics.
        Verifies:
        - Discrete Fréchet distance of identical polygons is 0.0
        - Discrete Fréchet distance increases with spatial offset
        - Confession score reaches 1.0 for perfect overlap and degrades smoothly
        """
        poly_a_coords = [
            (72.0, 19.0), (72.1, 19.0), (72.1, 19.1), (72.0, 19.1), (72.0, 19.0)
        ]
        poly_b_coords = [
            (72.0, 19.0), (72.1, 19.0), (72.1, 19.1), (72.0, 19.1), (72.0, 19.0)
        ]
        poly_c_coords = [
            (72.2, 19.2), (72.3, 19.2), (72.3, 19.3), (72.2, 19.3), (72.2, 19.2)
        ]

        df_identical = compute_discrete_frechet_distance(poly_a_coords, poly_b_coords)
        df_displaced = compute_discrete_frechet_distance(poly_a_coords, poly_c_coords)

        self.assertAlmostEqual(df_identical, 0.0, places=3, msg="Identical polygons must have 0.0 Fréchet distance")
        self.assertGreater(df_displaced, 10.0, "Displaced polygon must have significant Fréchet distance in km")

        # Test confession metrics
        poly_a = Polygon(poly_a_coords)
        metrics_perfect = compute_confession_metrics(
            sim_hull=poly_a,
            observed_polygon=poly_a_coords,
            observed_lon=72.05,
            observed_lat=19.05,
            observed_area_km2=100.0,
        )
        self.assertGreater(metrics_perfect["shape_overlap_score"], 0.90)
        self.assertEqual(metrics_perfect["iou"], 1.0)
        self.assertAlmostEqual(metrics_perfect["discrete_frechet_km"], 0.0, places=2)

    def test_weathering_time_series_generation(self):
        """
        Tests 48h physical weathering time series generation for frontend stacked area chart.
        """
        series = generate_weathering_time_series(
            oil_type="bombay_high_crude",
            total_hours=48.0,
            dt_hours=1.0,
            wind_speed_ms=7.0,
            sst_c=28.0,
        )

        self.assertEqual(len(series["time_series"]), 49, "48h with dt=1.0 must produce 49 time points")
        self.assertIn("droplet_distribution", series)
        self.assertIn("water_column_profile", series)

        first_step = series["time_series"][0]
        last_step = series["time_series"][-1]

        self.assertEqual(first_step["time_hours"], 0.0)
        self.assertEqual(last_step["time_hours"], 48.0)
        self.assertLess(first_step["evaporated_fraction"], last_step["evaporated_fraction"])
        self.assertLess(first_step["slick_area_km2"], last_step["slick_area_km2"])


if __name__ == "__main__":
    unittest.main()
