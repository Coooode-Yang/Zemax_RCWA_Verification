from pathlib import Path

import numpy as np

from src.grating_profile import (
    build_profile,
    expected_direction_l,
    map_direction_to_order,
    period_um,
    validate_profile,
)


def test_period_and_exact_triangular_geometry():
    profile = build_profile(650, 15, 25, 1.0, 0.8, 6.0)
    assert np.isclose(period_um(650), 1000 / 650)
    assert profile.layer_count == 25
    assert len(profile.layers) == 26
    check = validate_profile(profile)
    assert check["valid"]
    assert np.isclose(profile.height_um, profile.period_um * np.sin(np.deg2rad(15)) * np.cos(np.deg2rad(15)))


def test_direction_mapping_is_by_ray_direction():
    p = period_um(650)
    wavelength = 550.0
    optical_order = -1
    l = expected_direction_l(15.0, optical_order, wavelength, p)
    mapped, residual, propagation = map_direction_to_order(l, 0.0, 0.99, 15.0, wavelength, p)
    assert mapped == optical_order
    assert abs(residual) < 1e-12
    assert propagation == "transmission"


def test_flat_profile_has_no_relief_layers():
    profile = build_profile(650, 0, 25, 1.0, 0.8, 6.0)
    assert profile.layer_count == 0
    assert len(profile.layers) == 1
    assert not profile.layers[0].sections
