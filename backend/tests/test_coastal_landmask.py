import numpy as np
import pytest
from drift.landmask import is_land, is_land_point, enforce_coastal_slip

def test_mumbai_and_ocean_landmask():
    # Mumbai coordinates (land)
    assert is_land_point(72.88, 19.0) is True
    # Arabian sea open water (sea)
    assert is_land_point(71.0, 19.0) is False

def test_enforce_coastal_slip_deflection():
    # Particle starting at sea (72.70, 18.90) and stepping eastward into Mumbai mainland (73.00, 18.90)
    lons_old = np.array([72.70])
    lats_old = np.array([18.90])
    lons_new = np.array([73.00])
    lats_new = np.array([18.90])

    safe_lons, safe_lats, beached = enforce_coastal_slip(lons_old, lats_old, lons_new, lats_new)

    # Must be deflected off land into water
    assert is_land_point(safe_lons[0], safe_lats[0]) is False
    # Must be kept seaward of the Mumbai mainland coordinate
    assert safe_lons[0] < 73.00
