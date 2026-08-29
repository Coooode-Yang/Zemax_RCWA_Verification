"""Run the frozen MATLAB reference and its all-order companion."""

from __future__ import annotations

import argparse
import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from datetime import datetime, timezone

import numpy as np
import pandas as pd
from scipy.io import loadmat
import yaml

from grating_profile import (
    expected_direction_l,
    load_material_table,
    interpolate_al_index,
    period_um,
    rayleigh_anomaly,
    refined_wavelength_grid,
    wavelength_grid,
)


ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "results" / "raw" / "matlab"
LOG_DIR = ROOT / "logs" / "matlab_runs"
SCRATCH_DIR = ROOT / "scratch" / "matlab"

RAW_COLUMNS = [
    "solver", "case_id", "zone", "wavelength_nm", "line_density_per_mm", "period_um",
    "blaze_angle_deg", "incidence_angle_deg", "polarization", "fourier_max_order",
    "layer_count", "termination_um", "diffraction_order", "efficiency", "r_total",
    "t_total", "absorptance", "passivity_excess", "direction_l", "direction_m",
    "direction_n", "status", "message",
]


def _load_config() -> tuple[dict, list[dict]]:
    config = yaml.safe_load((ROOT / "configs" / "experiment_config.yaml").read_text(encoding="utf-8"))
    with (ROOT / "configs" / "validation_cases.csv").open(encoding="utf-8-sig", newline="") as handle:
        cases = list(csv.DictReader(handle))
    return config, cases


def _matlab_executable(config: dict) -> str:
    local_path = ROOT / "configs" / "local_paths.yaml"
    if local_path.exists():
        data = yaml.safe_load(local_path.read_text(encoding="utf-8")) or {}
        if data.get("matlab_executable"):
            return str(data["matlab_executable"])
    configured = shutil.which("matlab")
    if configured:
        return configured
    return "matlab"


def _matlab_call(
    case_id: str,
    zone: str,
    period: float,
    theta: float,
    incidence: float,
    wavelengths: list[float],
    order: int,
    layers: int,
    material_csv: Path,
    flat_mode: bool,
    tag: str,
    config: dict,
) -> dict[str, np.ndarray | float | str]:
    SCRATCH_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    token = f"{case_id}_{zone}_{tag}_{order}_{layers}_{len(wavelengths)}".replace("/", "_")
    request_path = SCRATCH_DIR / f"{token}.json"
    output_mat = SCRATCH_DIR / f"{token}.mat"
    request = {
        "period_um": period,
        "blaze_angle_deg": theta,
        "incidence_angle_deg": incidence,
        "wavelengths": wavelengths,
        "fourier_max_order": order,
        "layer_count": layers,
        "material_csv": str(material_csv.resolve()),
        "flat_mode": flat_mode,
    }
    request_path.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
    matlab_dir = ROOT / "matlab"
    command = (
        f"addpath('{matlab_dir.as_posix()}'); "
        f"run_matlab_json('{request_path.resolve().as_posix()}','{output_mat.resolve().as_posix()}');"
    )
    executable = _matlab_executable(config)
    started = datetime.now(timezone.utc).isoformat()
    completed = subprocess.run(
        [executable, "-batch", command],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    (LOG_DIR / f"{token}.stdout.txt").write_text(completed.stdout or "", encoding="utf-8")
    (LOG_DIR / f"{token}.stderr.txt").write_text(completed.stderr or "", encoding="utf-8")
    if completed.returncode != 0 or not output_mat.exists():
        raise RuntimeError(
            f"MATLAB failed for {case_id}/{zone}/{tag}, exit={completed.returncode}; "
            f"see {LOG_DIR / f'{token}.stderr.txt'}"
        )
    data = loadmat(output_mat)
    de_all = np.asarray(data["DE_all"], dtype=float)
    r_total = np.asarray(data["R_total"], dtype=float).reshape(-1)
    passivity = np.asarray(data["passivity_error"], dtype=float).reshape(-1)
    frozen_target = np.asarray(data["frozen_target"], dtype=float).reshape(-1)
    frozen_rtotal = np.asarray(data["frozen_rtotal"], dtype=float).reshape(-1)
    return {
        "wavelengths": np.asarray(wavelengths, dtype=float),
        "de_all": de_all,
        "r_total": r_total,
        "passivity": passivity,
        "frozen_target": frozen_target,
        "frozen_rtotal": frozen_rtotal,
        "frozen_consistency": float(max(np.max(np.abs(frozen_target - de_all[:, order + 1])) if not flat_mode else 0.0, np.max(np.abs(frozen_rtotal - r_total)))),
        "started": started,
    }


def _case_zones(case: dict) -> list[tuple[str, float]]:
    if case["case_type"] == "dual_zone":
        return [("zone1", float(case["theta1_deg"])), ("zone2", float(case["theta2_deg"]))]
    if case["case_type"] == "flat_al":
        return [("single", 0.0)]
    return [("zone1", float(case["theta1_deg"]))]


def _raw_path(case_id: str, zone: str, tag: str) -> Path:
    if tag == "production":
        return RAW_DIR / f"{case_id}_{zone}.csv"
    return RAW_DIR / "sweeps" / f"{case_id}_{zone}_{tag}.csv"


def _make_rows(
    case: dict,
    zone: str,
    theta: float,
    wavelengths: np.ndarray,
    result: dict,
    order: int,
    layers: int,
    termination: float,
    table: pd.DataFrame,
) -> pd.DataFrame:
    p = period_um(float(case["line_density_per_mm"]))
    rows: list[dict] = []
    de_all = np.asarray(result["de_all"])
    r_total = np.asarray(result["r_total"])
    target_consistency = float(result["frozen_consistency"])
    flat = case["case_type"] == "flat_al"
    for i, wavelength in enumerate(wavelengths):
        for harmonic in range(-order, order + 1):
            optical_order = -harmonic
            efficiency = float(de_all[i, harmonic + order])
            dl = expected_direction_l(float(case["inc_angle_deg"]), optical_order, float(wavelength), p)
            propagating = abs(dl) <= 1.0 + 1e-9
            dn = -float(np.sqrt(max(0.0, 1.0 - dl * dl))) if propagating else np.nan
            if flat and optical_order != 0:
                efficiency = 0.0
                dl, dn = np.nan, np.nan
            status = "ok" if np.isfinite(efficiency) and np.isfinite(r_total[i]) else "failed"
            message = (
                f"frozen_RCWA_Engine_Config_target_consistency={target_consistency:.6g}; "
                "MATLAB harmonic h maps to optical order -h; direction is analytical expectation"
            )
            rows.append({
                "solver": "matlab_rcwa",
                "case_id": case["case_id"],
                "zone": zone,
                "wavelength_nm": float(wavelength),
                "line_density_per_mm": float(case["line_density_per_mm"]),
                "period_um": p,
                "blaze_angle_deg": theta,
                "incidence_angle_deg": float(case["inc_angle_deg"]),
                "polarization": "TE",
                "fourier_max_order": order,
                "layer_count": 0 if flat else layers,
                "termination_um": np.nan,
                "diffraction_order": optical_order,
                "efficiency": max(0.0, efficiency),
                "r_total": max(0.0, float(r_total[i])),
                "t_total": 0.0,
                "absorptance": 1.0 - float(r_total[i]),
                "passivity_excess": max(float(result["passivity"][i]), 0.0),
                "direction_l": dl if propagating else np.nan,
                "direction_m": 0.0 if propagating else np.nan,
                "direction_n": dn if propagating else np.nan,
                "status": status,
                "message": message,
            })
    return pd.DataFrame(rows, columns=RAW_COLUMNS)


def _weighted_rows(case: dict, left: pd.DataFrame, right: pd.DataFrame) -> pd.DataFrame:
    weight = float(case["w1"])
    keys = ["wavelength_nm", "diffraction_order"]
    a = left.set_index(keys)
    b = right.set_index(keys)
    out = a.copy()
    for field in ["efficiency", "r_total", "t_total", "absorptance", "passivity_excess"]:
        out[field] = weight * a[field] + (1.0 - weight) * b[field]
    out["zone"] = "weighted"
    out["message"] = out["message"].astype(str) + f"; incoherent_area_weight_w1={weight:.16g}"
    return out.reset_index()[RAW_COLUMNS]


def run_case(
    case: dict,
    config: dict,
    order: int | None = None,
    layers: int | None = None,
    termination: float | None = None,
    tag: str = "production",
    resume: bool = True,
) -> list[Path]:
    order = int(order if order is not None else config["convergence"]["production_fourier_order"])
    layers = int(layers if layers is not None else config["convergence"]["production_layer_count"])
    termination = float(termination if termination is not None else config["convergence"]["production_termination_um"])
    material_csv = ROOT / config["paths"]["material_csv"]
    table = load_material_table(material_csv)
    base = wavelength_grid(float(case["wavelength_start_nm"]), float(case["wavelength_stop_nm"]), float(case["wavelength_step_nm"]))
    p = period_um(float(case["line_density_per_mm"]))
    base_results: dict[str, dict] = {}
    for zone, theta in _case_zones(case):
        base_results[zone] = _matlab_call(
            case["case_id"], zone, p, theta, float(case["inc_angle_deg"]), base,
            order, layers, material_csv, case["case_type"] == "flat_al", f"{tag}_base", config,
        )
    peaks = []
    for zone, result in base_results.items():
        if case["case_type"] != "flat_al":
            peaks.append(float(base[int(np.argmax(result["de_all"][:, order + 1]))]))
    wavelengths = np.asarray(
        refined_wavelength_grid(base, peaks, float(config["physics"]["local_refinement_half_width_nm"]), float(config["physics"]["local_refinement_step_nm"])),
        dtype=float,
    )
    outputs: list[Path] = []
    zone_frames: dict[str, pd.DataFrame] = {}
    for zone, theta in _case_zones(case):
        output = _raw_path(case["case_id"], zone, tag)
        if resume and tag == "production" and output.exists() and output.stat().st_size > 0:
            frame = pd.read_csv(output)
            if set(RAW_COLUMNS).issubset(frame.columns) and len(frame) > 0:
                zone_frames[zone] = frame[RAW_COLUMNS]
                outputs.append(output)
                continue
        result = _matlab_call(
            case["case_id"], zone, p, theta, float(case["inc_angle_deg"]), wavelengths.tolist(),
            order, layers, material_csv, case["case_type"] == "flat_al", tag, config,
        )
        frame = _make_rows(case, zone, theta, wavelengths, result, order, layers, termination, table)
        output.parent.mkdir(parents=True, exist_ok=True)
        frame.to_csv(output, index=False)
        zone_frames[zone] = frame
        outputs.append(output)
    if case["case_type"] == "dual_zone":
        weighted = _weighted_rows(case, zone_frames["zone1"], zone_frames["zone2"])
        output = _raw_path(case["case_id"], "weighted", tag)
        output.parent.mkdir(parents=True, exist_ok=True)
        weighted.to_csv(output, index=False)
        outputs.append(output)
    return outputs


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-id", default=None)
    parser.add_argument("--order", type=int, default=None)
    parser.add_argument("--layers", type=int, default=None)
    parser.add_argument("--termination", type=float, default=None)
    parser.add_argument("--tag", default="production")
    parser.add_argument("--no-resume", action="store_true")
    args = parser.parse_args()
    config, cases = _load_config()
    selected = [c for c in cases if c["enabled"].strip().lower() in {"1", "true", "yes"} and (args.case_id is None or c["case_id"] == args.case_id)]
    if not selected:
        raise SystemExit(f"No enabled case matched {args.case_id!r}")
    for case in selected:
        paths = run_case(case, config, args.order, args.layers, args.termination, args.tag, not args.no_resume)
        print(json.dumps({"case_id": case["case_id"], "outputs": [str(p) for p in paths]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
