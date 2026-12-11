"""Geometry, material and order-mapping helpers for the validation experiment."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable
import hashlib

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class Section:
    """One normalized section in a Zemax user-defined RCWA layer."""

    shift: float
    width: float
    n: float
    imag: float


@dataclass(frozen=True)
class Layer:
    """One homogeneous layer, followed by zero or more sections."""

    thickness_um: float
    background_n: float
    background_imag: float
    sections: tuple[Section, ...]


@dataclass(frozen=True)
class Profile:
    period_um: float
    blaze_angle_deg: float
    layer_count: int
    termination_um: float
    layers: tuple[Layer, ...]
    height_um: float


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def load_material_table(path: str | Path) -> pd.DataFrame:
    table = pd.read_csv(path)
    expected = ["wavelength_nm", "n", "k"]
    if list(table.columns) != expected:
        raise ValueError(f"Material table must have columns {expected}, got {list(table.columns)}")
    if table["wavelength_nm"].duplicated().any() or not table["wavelength_nm"].is_monotonic_increasing:
        raise ValueError("Material wavelengths must be strictly increasing")
    if (table[["n", "k"]] <= 0).any().any():
        raise ValueError("Material n and k must be positive; the physical index is n-i*k")
    return table


def interpolate_al_index(table: pd.DataFrame, wavelength_nm: float) -> complex:
    if not float(table.wavelength_nm.min()) <= wavelength_nm <= float(table.wavelength_nm.max()):
        raise ValueError(f"Wavelength {wavelength_nm} nm is outside the material table")
    n = float(np.interp(wavelength_nm, table.wavelength_nm, table.n))
    k = float(np.interp(wavelength_nm, table.wavelength_nm, table.k))
    return complex(n, -k)


def period_um(line_density_per_mm: float) -> float:
    if line_density_per_mm <= 0:
        raise ValueError("Line density must be positive")
    return 1000.0 / float(line_density_per_mm)


def _layer_section(period: float, theta_deg: float, layer_index: int, layer_count: int, n: float, k: float) -> Section:
    theta = np.deg2rad(theta_deg)
    height = period * np.sin(theta) * np.cos(theta)
    dz = height / layer_count
    h = height - (layer_index - 0.5) * dz
    if abs(np.tan(theta)) < 1e-14:
        x_left, x_right = 0.0, period
    else:
        x_left = h / np.tan(theta)
        x_right = period - h * np.tan(theta)
    shift = (x_left + x_right) / (2.0 * period)
    width = (x_right - x_left) / period
    return Section(float(shift), float(width), float(n), float(-k))


def build_profile(
    line_density_per_mm: float,
    blaze_angle_deg: float,
    layer_count: int,
    termination_um: float,
    n: float,
    k: float,
) -> Profile:
    """Build the staircase layer discretization of the blazed triangular grating."""

    if layer_count < 1:
        raise ValueError("layer_count must be positive")
    if termination_um <= 0:
        raise ValueError("termination_um must be positive")
    if not 0.0 <= blaze_angle_deg < 45.0:
        raise ValueError("This experiment expects blaze angles in [0, 45) degrees")

    p = period_um(line_density_per_mm)
    theta = np.deg2rad(blaze_angle_deg)
    height = p * np.sin(theta) * np.cos(theta)
    if abs(height) < 1e-14:
        layers = (Layer(float(termination_um), float(n), float(-k), ()),)
        return Profile(p, blaze_angle_deg, 0, termination_um, layers, 0.0)

    layers: list[Layer] = []
    for layer_index in range(1, layer_count + 1):
        section = _layer_section(p, blaze_angle_deg, layer_index, layer_count, n, k)
        layers.append(Layer(float(height / layer_count), 1.0, 0.0, (section,)))
    # The termination is part of the finite Zemax stack; outside and substrate
    # remain air, so this is also a direct record of the finite-thickness test.
    layers.append(Layer(float(termination_um), float(n), float(-k), ()))
    return Profile(p, blaze_angle_deg, layer_count, termination_um, tuple(layers), float(height))


def validate_profile(profile: Profile, atol: float = 1e-10) -> dict[str, float | bool]:
    if not profile.layers:
        raise ValueError("Profile has no layers")
    total = sum(layer.thickness_um for layer in profile.layers)
    expected = profile.height_um + profile.termination_um
    section_errors: list[float] = []
    for layer in profile.layers[:-1]:
        if len(layer.sections) != 1:
            raise ValueError("Triangular profile must have one aluminum section per slice")
        section = layer.sections[0]
        start = section.shift - section.width / 2.0
        stop = section.shift + section.width / 2.0
        if start < -atol or stop > 1.0 + atol or section.width <= 0:
            raise ValueError(f"Invalid normalized section bounds: {start}, {stop}")
        section_errors.append(max(abs(start), abs(stop - 1.0), 0.0))
    return {
        "valid": bool(abs(total - expected) <= atol and all(e <= 1.0 for e in section_errors)),
        "total_thickness_um": float(total),
        "expected_thickness_um": float(expected),
        "max_section_bound_abs": float(max(section_errors, default=0.0)),
    }


def user_grating_text(profile: Profile) -> str:
    """Serialize the official Number of layer / Layer / Section format."""

    # Keep the file deliberately comment-free. The vendor parser accepts the
    # documented keyword/value records, but older RCWA DLL builds do not
    # consistently skip comment lines before the first keyword.
    lines = ["Number of layer", str(len(profile.layers))]
    for layer in profile.layers:
        lines.extend(
            [
                "Layer",
                f"{len(layer.sections)} {layer.thickness_um:.16g} {layer.background_n:.16g} {layer.background_imag:.16g}",
            ]
        )
        for section in layer.sections:
            lines.extend(
                [
                    "Section",
                    f"{section.shift:.16g} {section.width:.16g} {section.n:.16g} {section.imag:.16g}",
                ]
            )
    return "\n".join(lines) + "\n"


def write_user_grating_file(profile: Profile, path: str | Path) -> str:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(user_grating_text(profile), encoding="utf-8")
    return sha256_file(output)


def expected_direction_l(incident_angle_deg: float, optical_order: int, wavelength_nm: float, period: float) -> float:
    """Tangential direction cosine for Zemax optical order convention."""

    return float(np.sin(np.deg2rad(incident_angle_deg)) + optical_order * (wavelength_nm / 1000.0) / period)


def map_direction_to_order(
    direction_l: float,
    direction_m: float,
    direction_n: float,
    incident_angle_deg: float,
    wavelength_nm: float,
    period: float,
) -> tuple[int, float, str]:
    """Map a traced ray by direction, never by an efficiency peak."""

    raw = (direction_l - np.sin(np.deg2rad(incident_angle_deg))) * period / (wavelength_nm / 1000.0)
    order = int(np.rint(raw))
    residual = direction_l - expected_direction_l(incident_angle_deg, order, wavelength_nm, period)
    propagation = "reflection" if direction_n < 0 else "transmission"
    return order, float(residual), propagation


def fresnel_te(n_complex: complex, incidence_angle_deg: float, n_incident: float = 1.0) -> float:
    theta = np.deg2rad(incidence_angle_deg)
    sin_t = n_incident * np.sin(theta) / n_complex
    cos_i = np.cos(theta)
    cos_t = np.sqrt(1.0 - sin_t * sin_t + 0j)
    rs = (n_incident * cos_i - n_complex * cos_t) / (n_incident * cos_i + n_complex * cos_t)
    return float(abs(rs) ** 2)


def rayleigh_anomaly(
    incident_angle_deg: float,
    wavelength_nm: float,
    period: float,
    order_min: int,
    order_max: int,
    tolerance: float = 2e-3,
) -> bool:
    values = [abs(expected_direction_l(incident_angle_deg, order, wavelength_nm, period)) for order in range(order_min, order_max + 1)]
    return any(abs(value - 1.0) <= tolerance for value in values)


def wavelength_grid(start_nm: float, stop_nm: float, step_nm: float) -> list[float]:
    count = int(round((stop_nm - start_nm) / step_nm))
    return [float(start_nm + index * step_nm) for index in range(count + 1)]


def refined_wavelength_grid(
    base: Iterable[float],
    peaks_nm: Iterable[float],
    half_width_nm: float = 10.0,
    step_nm: float = 1.0,
) -> list[float]:
    values = set(float(x) for x in base)
    for peak in peaks_nm:
        left = max(min(values), float(peak) - half_width_nm)
        right = min(max(values), float(peak) + half_width_nm)
        count = int(round((right - left) / step_nm))
        values.update(left + i * step_nm for i in range(count + 1))
    return sorted(values)
