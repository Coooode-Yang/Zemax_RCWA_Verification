"""Run small, auditable MATLAB/Zemax convergence sweeps at registered points."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

import run_matlab_reference as mr
import zemax_runner as zr


ROOT = zr.ROOT
POINTS = ROOT / "results" / "processed" / "convergence_points.csv"
SWEEP_DIR = ROOT / "results" / "raw" / "sweeps" / "convergence"


def _case_zone_theta(case: dict, zone: str) -> float:
    if zone == "zone1":
        return float(case["theta1_deg"])
    if zone == "zone2":
        return float(case["theta2_deg"])
    return 0.0


def _peak_wavelength(case: dict, zone: str) -> float:
    path = ROOT / "results" / "raw" / "matlab" / f"{case['case_id']}_{zone}.csv"
    frame = pd.read_csv(path)
    target = frame[frame["diffraction_order"].astype(int).eq(-1)].copy()
    if target.empty:
        raise RuntimeError(f"No MATLAB target-order rows in {path}")
    return float(target.loc[target["efficiency"].astype(float).idxmax(), "wavelength_nm"])


def _matlab_target(case: dict, zone: str, wavelength: float, order: int, layers: int, config: dict) -> float:
    p = mr.period_um(float(case["line_density_per_mm"]))
    theta = _case_zone_theta(case, zone)
    material = ROOT / config["paths"]["material_csv"]
    result = mr._matlab_call(
        case["case_id"], zone, p, theta, float(case["inc_angle_deg"]), [wavelength],
        order, layers, material, case["case_type"] == "flat_al", "convergence", config,
    )
    return float(np.asarray(result["de_all"])[0, order + 1])


def _zemax_target(
    case: dict,
    zone: str,
    wavelength: float,
    config: dict,
    order: int,
    layers: int,
    termination: float,
    file_number: int,
    user_file: Path,
    tag: str,
) -> float:
    theta = _case_zone_theta(case, zone)
    request, segment_csv, metadata = zr._write_request(
        case, zone, theta, [wavelength], config, order, layers, termination,
        file_number, user_file, tag,
    )
    if not segment_csv.exists() or segment_csv.stat().st_size == 0:
        zr._run_api(request, request.stem)
    if not segment_csv.exists():
        raise RuntimeError(f"No segment evidence for {request}")
    segments = pd.read_csv(segment_csv)
    frame = zr._convert_segments(
        case, zone, theta, [wavelength], segments, order, layers, termination,
        file_number, metadata,
    )
    target = frame[frame["diffraction_order"].astype(int).eq(-1)]
    if target.empty:
        raise RuntimeError(f"No Zemax target-order row for {request}")
    return float(target.iloc[0]["efficiency"])


def _base_value(case: dict, zone: str, solver: str, wavelength: float, order: int, layers: int, termination: float) -> float | None:
    directory = ROOT / "results" / "raw" / ("matlab" if solver == "matlab_rcwa" else "zemax")
    path = directory / f"{case['case_id']}_{zone}.csv"
    if not path.exists():
        return None
    frame = pd.read_csv(path)
    rows = frame[
        frame["diffraction_order"].astype(int).eq(-1)
        & np.isclose(frame["wavelength_nm"].astype(float), wavelength, atol=1e-6)
        & frame["fourier_max_order"].astype(int).eq(order)
        & frame["layer_count"].astype(int).eq(layers)
    ]
    if rows.empty:
        return None
    return float(rows.iloc[-1]["efficiency"])


def _append(rows: list[dict], solver: str, case: dict, zone: str, sweep_type: str, setting: str, setting_numeric: float, wavelength: float, order: int, layers: int, termination: float, target: float) -> None:
    rows.append({
        "solver": solver, "case_id": case["case_id"], "zone": zone,
        "sweep_type": sweep_type, "setting": setting, "setting_numeric": setting_numeric,
        "target_wavelength_nm": wavelength, "fourier_max_order": order,
        "layer_count": layers, "termination_um": termination,
        "target_efficiency": target,
    })


def run() -> dict[str, object]:
    config, cases = zr._load_config()
    case_map = {row["case_id"]: row for row in cases}
    file_number, user_file = zr.reserve_user_grating_file(config)
    rows: list[dict] = []
    jobs: list[tuple[str, str, str, list[tuple[int, int, float]]]] = [
        ("single_center", "zone1", "fourier_order", [(10, 25, 1.0), (15, 25, 1.0), (20, 25, 1.0), (25, 25, 1.0)]),
        ("single_center", "zone1", "layer_count", [(25, 25, 1.0), (25, 50, 1.0), (25, 80, 1.0), (25, 100, 1.0)]),
        ("single_center", "zone1", "termination", [(25, 100, 0.2), (25, 100, 0.5), (25, 100, 1.0), (25, 100, 2.0)]),
        ("single_high_density", "zone1", "production_check", [(25, 100, 1.0)]),
        ("single_shallow_blaze", "zone1", "production_check", [(25, 100, 1.0)]),
        ("dual_center", "zone1", "production_check", [(25, 100, 1.0)]),
        ("dual_weight_low", "zone1", "production_check", [(25, 100, 1.0)]),
        ("dual_weight_high", "zone2", "production_check", [(25, 100, 1.0)]),
    ]
    seen: set[tuple[str, str, int, int, float]] = set()
    completed = 0
    failures: list[dict[str, str]] = []
    for case_id, zone, sweep_type, settings in jobs:
        case = case_map[case_id]
        wavelength = _peak_wavelength(case, zone)
        for order, layers, termination in settings:
            key = (case_id, zone, order, layers, termination)
            if key in seen:
                continue
            seen.add(key)
            if sweep_type == "fourier_order":
                setting = f"M{order}"
                numeric = float(order)
            elif sweep_type == "layer_count":
                setting = f"N{layers}"
                numeric = float(layers)
            elif sweep_type == "termination":
                setting = f"T{termination:g}"
                numeric = float(termination)
            else:
                setting = f"M{order}_N{layers}_T{termination:g}"
                numeric = float(order)
            try:
                matlab = _base_value(case, zone, "matlab_rcwa", wavelength, order, layers, termination)
                if matlab is None:
                    matlab = _matlab_target(case, zone, wavelength, order, layers, config)
                _append(rows, "matlab_rcwa", case, zone, sweep_type, setting, numeric, wavelength, order, layers, termination, matlab)
                tag = f"conv_{sweep_type}_{order}_{layers}_{int(round(termination * 1000))}"
                zemax = _base_value(case, zone, "zemax_user_rcwa", wavelength, order, layers, termination)
                if zemax is None:
                    zemax = _zemax_target(case, zone, wavelength, config, order, layers, termination, file_number, user_file, tag)
                _append(rows, "zemax_user_rcwa", case, zone, sweep_type, setting, numeric, wavelength, order, layers, termination, zemax)
                completed += 1
                print(json.dumps({"case_id": case_id, "zone": zone, "sweep_type": sweep_type, "setting": setting, "wavelength_nm": wavelength, "matlab": matlab, "zemax": zemax}, ensure_ascii=False), flush=True)
            except Exception as exc:
                failures.append({"case_id": case_id, "zone": zone, "sweep_type": sweep_type, "setting": setting, "error": f"{type(exc).__name__}: {exc}"})
                print(json.dumps(failures[-1], ensure_ascii=False), flush=True)
    columns = ["solver", "case_id", "zone", "sweep_type", "setting", "setting_numeric", "target_wavelength_nm", "fourier_max_order", "layer_count", "termination_um", "target_efficiency"]
    pd.DataFrame(rows, columns=columns).to_csv(POINTS, index=False)
    (SWEEP_DIR / "sweep_summary.json").parent.mkdir(parents=True, exist_ok=True)
    (SWEEP_DIR / "sweep_summary.json").write_text(json.dumps({"completed_settings": completed, "row_count": len(rows), "failures": failures}, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"completed_settings": completed, "row_count": len(rows), "failures": failures}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    result = run()
    print(json.dumps(result, ensure_ascii=False))
    return 0 if not result["failures"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
