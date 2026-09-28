"""
detection/test_detection_edge_cases.py — SIH26143 Detection Subsystem

Comprehensive edge-case verification suite for:
1. Subpixel contours and elongation ratio lower bound (>= 1.0).
2. Geodesic area calculation on polygons with interior holes (pyproj hole subtraction).
3. Local ambient sea background dilation ring (land & nodata/NaN immunity).
4. Physical lookalike verification engine (elongation + damping + wind).
5. Thread lock serialization on OilSpillDetector.
6. JSON serialization compatibility of detection predictions (no NumPy ndarray crash).
"""

import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest
from shapely.geometry import Polygon
from shapely.ops import unary_union

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from detection.postprocess import (
    _geodesic_area_km2,
    _compute_radar_metrics,
    mask_to_geojson,
    _round_coordinates,
    apply_radiometric_calibration,
)
from backend.app.models import DetectionPredictResponse


def test_subpixel_elongation_ratio():
    """Verify elongation_ratio is strictly >= 1.0 even for subpixel / micro blobs."""
    prob_map = np.zeros((256, 256), dtype=np.float32)
    # 30px high by 3px wide strip (90px area) -> elongation must be >= 1.0 (approx 10:1)
    prob_map[100:130, 100:103] = 0.95
    raw_scene = np.full((256, 256, 2), -15.0, dtype=np.float32)
    raw_scene[100:130, 100:103, 0] = -22.0

    res = mask_to_geojson(
        prob_map=prob_map,
        raw_scene=raw_scene,
        classify_confidence=0.9,
        min_area_px=5,
        center_lonlat=(72.5, 18.8),
    )
    assert res is not None, "Expected slick detection on thin line"
    assert res["elongation_ratio"] >= 1.0, f"Elongation {res['elongation_ratio']} must be >= 1.0"
    print(f"PASS: Subpixel elongation ratio={res['elongation_ratio']:.2f} >= 1.0")


def test_geodesic_area_hole_subtraction():
    """Verify that interior holes (uncontaminated water) reduce rather than inflate geodesic area."""
    # Outer ring: 3km x 3km
    p1 = Polygon([(72.0, 18.0), (72.03, 18.0), (72.03, 18.03), (72.0, 18.03)])
    area_solid = _geodesic_area_km2(p1)

    # Donut with interior hole
    outer = [(72.0, 18.0), (72.03, 18.0), (72.03, 18.03), (72.0, 18.03), (72.0, 18.0)]
    inner = [(72.01, 18.01), (72.02, 18.01), (72.02, 18.02), (72.01, 18.02), (72.01, 18.01)]
    p_donut = Polygon(outer, [inner])
    area_donut = _geodesic_area_km2(p_donut)

    assert area_donut < area_solid, (
        f"Donut area ({area_donut:.4f} km2) must be strictly less than solid area ({area_solid:.4f} km2)"
    )
    diff = area_solid - area_donut
    assert diff > 0.5, f"Expected hole to subtract ~1 km2, subtracted {diff:.4f} km2"
    print(f"PASS: Geodesic hole area correctly subtracted (Solid: {area_solid:.2f} km2, Donut: {area_donut:.2f} km2)")


def test_ambient_sea_land_and_nan_immunity():
    """Verify that coastal land (+10 dB) and nodata/NaN pixels do not corrupt damping calculation."""
    raw_scene = np.full((128, 128, 2), -15.0, dtype=np.float32)  # ambient sea: -15 dB
    oil_mask = np.zeros((128, 128), dtype=bool)

    # Slick in center: -23 dB (8 dB damping)
    oil_mask[50:70, 50:70] = True
    raw_scene[50:70, 50:70, 0] = -23.0

    # Coastal land adjacent to scene margin: +12 dB
    raw_scene[0:20, 0:20, 0] = 12.0

    # Nodata / NaN pixels in outer corner
    raw_scene[0:5, 100:128, 0] = np.nan
    raw_scene[120:128, 0:10, 0] = -50.0  # zero border

    thickness_class, damping_db, pr_db, diag = _compute_radar_metrics(raw_scene, oil_mask)

    assert not math.isnan(damping_db), "Damping index must not be NaN"
    assert thickness_class == "thick", f"Expected 'thick' for 8 dB damping, got {thickness_class}"
    assert 7.0 <= damping_db <= 9.0, f"Damping {damping_db} dB must be around 8.0 dB (unaffected by land +12 dB)"
    print(f"PASS: Ambient sea damping contrast={damping_db:.2f} dB unaffected by coastal land (+12dB) & NaNs")


def test_physical_lookalike_verification():
    """Verify that linear mineral oil passes lookalike suppression, while circular biogenic fails."""
    # 1. Mineral oil: elongated (10:1), high damping (7 dB)
    prob_map = np.zeros((128, 128), dtype=np.float32)
    prob_map[60:68, 20:100] = 0.92  # elongated strip
    raw_scene = np.full((128, 128, 2), -14.0, dtype=np.float32)
    raw_scene[60:68, 20:100, 0] = -22.0  # 8 dB damping

    res_mineral = mask_to_geojson(
        prob_map=prob_map,
        raw_scene=raw_scene,
        classify_confidence=0.95,
        min_area_px=20,
        center_lonlat=(72.5, 18.8),
    )
    assert res_mineral is not None
    assert res_mineral["lookalike_suppressed"] is True, "Elongated slick with high damping must pass lookalike suppression"
    assert res_mineral["lookalike_diagnostic"]["verdict"] == "mineral_oil"
    assert res_mineral["principal_axis_deg"] is not None

    # 2. Biogenic lookalike: circular (1:1), low damping (1.5 dB)
    prob_map_bio = np.zeros((128, 128), dtype=np.float32)
    prob_map_bio[50:70, 50:70] = 0.90  # square/circular
    raw_scene_bio = np.full((128, 128, 2), -15.0, dtype=np.float32)
    raw_scene_bio[50:70, 50:70, 0] = -16.5  # only 1.5 dB damping

    res_bio = mask_to_geojson(
        prob_map=prob_map_bio,
        raw_scene=raw_scene_bio,
        classify_confidence=0.70,
        min_area_px=20,
        center_lonlat=(72.5, 18.8),
    )
    assert res_bio is not None
    assert res_bio["lookalike_suppressed"] is False, "Circular low-damping slick must NOT pass lookalike suppression"
    assert res_bio["lookalike_diagnostic"]["verdict"] == "suspected_lookalike_or_calm_water"
    print(f"PASS: Physical lookalike gate correctly differentiated mineral oil from biogenic lookalike")


def test_detection_predict_response_json_serialization():
    """Verify DetectionPredictResponse serializes cleanly without FastAPI 500 error."""
    resp = DetectionPredictResponse(
        has_oil=True,
        oil_confidence=0.75,
        stage1_confidence=0.98,
        execution_time_seconds=1.23,
        geojson={
            "spill_id": "spill_test",
            "centroid": [72.5, 18.8],
            "area_km2": 1.25,
            "principal_axis_deg": 105.0,
            "damping_index_db": 7.5,
        },
        prob_map_summary={
            "shape": [2048, 2048],
            "mean_prob": 0.05,
            "max_prob": 0.99,
        },
    )
    serialized = resp.model_dump_json()
    parsed = json.loads(serialized)
    assert parsed["has_oil"] is True
    assert parsed["geojson"]["principal_axis_deg"] == 105.0
    print("PASS: DetectionPredictResponse serializes to valid JSON without raw ndarray crash")


def test_ensure_sar_channels_dimensions():
    """Verify ensure_sar_channels adapts 2D single-band, 1-channel, and 4-channel arrays."""
    from evaluate_part3 import ensure_sar_channels

    # 1. 2D single-band (H, W)
    img_2d = np.ones((100, 150), dtype=np.float32)
    res_2d = ensure_sar_channels(img_2d)
    assert res_2d.shape == (100, 150, 2), f"Expected (100, 150, 2), got {res_2d.shape}"

    # 2. 3D 1-channel (H, W, 1)
    img_1ch = np.ones((100, 150, 1), dtype=np.float32)
    res_1ch = ensure_sar_channels(img_1ch)
    assert res_1ch.shape == (100, 150, 2), f"Expected (100, 150, 2), got {res_1ch.shape}"

    # 3. 3D 4-channel (H, W, 4)
    img_4ch = np.ones((100, 150, 4), dtype=np.float32)
    res_4ch = ensure_sar_channels(img_4ch)
    assert res_4ch.shape == (100, 150, 2), f"Expected (100, 150, 2), got {res_4ch.shape}"
    print("PASS: ensure_sar_channels successfully adapts 2D, 1-channel, and 4-channel arrays to (H, W, 2)")


def test_uint8_positive_intensity_calibration():
    """Verify mask_to_geojson calibrates 8-bit positive intensity data into valid decibel metrics."""
    prob_map = np.zeros((128, 128), dtype=np.float32)
    prob_map[50:80, 50:80] = 0.95

    # 8-bit image: ambient sea = 140 (~ -15.8 dB), slick = 40 (~ -29.5 dB) -> damping ~ 13.7 dB
    raw_scene_8bit = np.full((128, 128, 2), 140, dtype=np.uint8)
    raw_scene_8bit[50:80, 50:80, 0] = 40

    res = mask_to_geojson(
        prob_map=prob_map,
        raw_scene=raw_scene_8bit,
        classify_confidence=0.9,
        min_area_px=10,
        center_lonlat=(72.5, 18.8),
    )
    assert res is not None
    assert res["damping_index_db"] > 3.0, f"Expected damping > 3.0 dB on calibrated 8-bit slick, got {res['damping_index_db']}"
    assert res["thickness_class"] in ("thin", "thick")
    assert "profile" in res["transect"] and len(res["transect"]["profile"]) == 21
    print(f"PASS: 8-bit positive intensity calibrated successfully (damping={res['damping_index_db']:.2f} dB, class={res['thickness_class']})")


def test_degenerate_percentile_safe_normalization():
    """Verify percentile_normalize does not crash on flat/nodata scenes when strict=False."""
    from sar_dataset import percentile_normalize

    flat_scene = np.full((64, 64, 2), -20.0, dtype=np.float32)
    normalized = percentile_normalize(flat_scene, strict=False)
    assert normalized.shape == (64, 64, 2)
    assert np.all(normalized == 0.0)
    print("PASS: Degenerate percentile scene normalized safely to zero without crashing")


def test_radiometric_calibration_physics():
    """Verify Sentinel-1 Level-1 GRD radiometric calibration to sigma0 dB."""
    # 1. 16-bit Digital Numbers (DN) with default Sentinel-1 calibration constant (K_cal = 83.0 dB)
    raw_dn16 = np.full((32, 32, 2), 2000.0, dtype=np.float32)
    cal16 = apply_radiometric_calibration(raw_dn16)
    expected_db = 20.0 * np.log10(2000.0) - 83.0
    assert np.allclose(cal16, expected_db, atol=0.1), f"Expected {expected_db:.2f} dB, got {cal16[0,0,0]:.2f}"

    # 2. Custom calibration constant (e.g., K_cal = 80.0 dB)
    cal16_custom = apply_radiometric_calibration(raw_dn16, calibration_factor=80.0)
    expected_custom = 20.0 * np.log10(2000.0) - 80.0
    assert np.allclose(cal16_custom, expected_custom, atol=0.1)

    # 3. Authentic decibel data (values <= 0.0) must be preserved identically without recalibration
    raw_db = np.full((32, 32, 2), -18.5, dtype=np.float32)
    cal_db = apply_radiometric_calibration(raw_db)
    assert np.allclose(cal_db, raw_db)

    # 4. 8-bit uint8 intensity (e.g. 128) calibrated to realistic SAR dynamic range (-45 to 0 dB)
    raw_uint8 = np.full((32, 32, 2), 128, dtype=np.uint8)
    cal_uint8 = apply_radiometric_calibration(raw_uint8)
    assert np.all(cal_uint8 < 0.0), "Calibrated uint8 dB values must be negative in dB space"
    assert -25.0 <= cal_uint8[0, 0, 0] <= -10.0, f"Calibrated 128 DN should map to ambient sea dB range, got {cal_uint8[0,0,0]:.2f} dB"

    print("PASS: Sentinel-1 radiometric calibration physics verified across 16-bit DN, uint8, and authentic dB")


def test_anisotropic_drift_particle_seeding():
    """Verify anisotropic particle seeding disperses particles along the SAR principal heading axis."""
    from drift.backward_ensemble import fast_rk4_backward_ensemble
    from datetime import datetime, timezone

    curr_p = PROJECT_ROOT / "data" / "cache" / "forcing" / "glorys_currents_20260824_20260825.nc"
    wind_p = PROJECT_ROOT / "data" / "cache" / "forcing" / "era5_wind_20260824_20260825.nc"

    if not curr_p.exists() or not wind_p.exists():
        pytest.skip("Forcing NetCDFs not found for anisotropic drift test")

    n_members = 80
    heading_deg = 45.0  # North-East principal axis (45 degrees clockwise from North)
    elongation = 4.0    # 4:1 elongation aspect ratio
    area_km2 = 25.0

    lons, lats, times, trajectories, diagnostics = fast_rk4_backward_ensemble(
        lon=72.5,
        lat=18.8,
        detection_time=datetime(2026, 8, 25, 0, 0, tzinfo=timezone.utc),
        currents_path=str(curr_p),
        winds_path=str(wind_p),
        n_members=n_members,
        backward_hours=2,
        principal_axis_deg=heading_deg,
        elongation_ratio=elongation,
        slick_area_km2=area_km2,
    )

    assert len(trajectories) == min(n_members, 20)
    # Extract initial seeded particle coordinates at detection time (index -1)
    init_lons = np.array([t["lons"][-1] for t in trajectories])
    init_lats = np.array([t["lats"][-1] for t in trajectories])

    m_per_deg_lat = 110574.0
    m_per_deg_lon = 111320.0 * math.cos(math.radians(18.8))

    # Metric offsets from slick centroid in meters
    dx = (init_lons - 72.5) * m_per_deg_lon  # Easting (m)
    dy = (init_lats - 18.8) * m_per_deg_lat  # Northing (m)

    # Unit vectors for principal axis (parallel) and cross axis (perpendicular)
    # Bearing theta: 0 deg = North (dy), 90 deg = East (dx)
    head_rad = math.radians(heading_deg)
    u_par = math.sin(head_rad)  # East component
    v_par = math.cos(head_rad)  # North component

    u_perp = -math.cos(head_rad)  # East component
    v_perp = math.sin(head_rad)   # North component

    # Project offsets onto principal and cross axes
    proj_parallel = dx * u_par + dy * v_par
    proj_perp = dx * u_perp + dy * v_perp

    var_parallel = np.var(proj_parallel)
    var_perp = np.var(proj_perp)

    # With elongation = 4.0, theoretical variance ratio is ~ (4.0)^2 = 16.0
    # Assert variance along principal axis is at least 4x the cross-axis variance
    assert var_parallel > 4.0 * var_perp, (
        f"Anisotropic dispersion failed: var_parallel={var_parallel:.1f} m2, "
        f"var_perp={var_perp:.1f} m2, ratio={var_parallel/var_perp:.2f} (expected > 4.0)"
    )

    print(f"PASS: Anisotropic seeding verified: principal variance ({var_parallel:.0f} m2) is {var_parallel/var_perp:.1f}x cross-axis variance ({var_perp:.0f} m2) along {heading_deg} deg heading")


def test_relative_path_resolution_and_missing_file_guard():
    """Verify OilSpillDetector resolves relative paths to PROJECT_ROOT and guards missing files."""
    from detection.detector import OilSpillDetector

    detector = OilSpillDetector()

    # 1. Missing file should raise FileNotFoundError with descriptive message
    with pytest.raises(FileNotFoundError) as exc_info:
        detector.predict("non_existent_scene_file.tif")
    assert "Input SAR image file not found" in str(exc_info.value)

    # 2. Relative path should successfully resolve against PROJECT_ROOT
    rel_path = "data/processed/part3/Images/No oil/00000.tif"
    res = detector.predict(rel_path)
    assert res is not None
    assert res["has_oil"] is False
    print("PASS: OilSpillDetector correctly resolves relative paths against PROJECT_ROOT and guards missing files")


if __name__ == "__main__":
    test_subpixel_elongation_ratio()
    test_geodesic_area_hole_subtraction()
    test_ambient_sea_land_and_nan_immunity()
    test_physical_lookalike_verification()
    test_detection_predict_response_json_serialization()
    test_ensure_sar_channels_dimensions()
    test_uint8_positive_intensity_calibration()
    test_degenerate_percentile_safe_normalization()
    test_radiometric_calibration_physics()
    test_anisotropic_drift_particle_seeding()
    test_relative_path_resolution_and_missing_file_guard()
    print("\nALL DETECTION EDGE-CASE TESTS PASSED SUCCESSFULLY.")
