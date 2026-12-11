"""Run Ansys Zemax OpticStudio RCWA through the Windows PowerShell 5.1 API host."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import yaml

from grating_profile import (
    build_profile,
    interpolate_al_index,
    load_material_table,
    map_direction_to_order,
    period_um,
    wavelength_grid,
)


ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "results" / "raw" / "zemax"
LOG_DIR = ROOT / "logs" / "zemax_runs"
SCRATCH_DIR = ROOT / "scratch" / "zemax"
RESERVATION_LOG = ROOT / "logs" / "user_grating_file.json"

RAW_COLUMNS = [
    "solver", "case_id", "zone", "wavelength_nm", "line_density_per_mm", "period_um",
    "blaze_angle_deg", "incidence_angle_deg", "polarization", "fourier_max_order",
    "layer_count", "termination_um", "diffraction_order", "efficiency", "r_total",
    "t_total", "absorptance", "passivity_excess", "direction_l", "direction_m",
    "direction_n", "status", "message",
]


def _load_config() -> tuple[dict, list[dict]]:
    config = yaml.safe_load((ROOT / "configs" / "experiment_config.yaml").read_text(encoding="utf-8"))
    local_path = ROOT / "configs" / "local_paths.yaml"
    if local_path.exists():
        local_data = yaml.safe_load(local_path.read_text(encoding="utf-8")) or {}
        if local_data.get("zemax_install_dir"):
            config["zemax"]["install_dir_default"] = str(local_data["zemax_install_dir"])
        if local_data.get("zemax_data_root"):
            config["zemax"]["data_root_default"] = str(local_data["zemax_data_root"])
    with (ROOT / "configs" / "validation_cases.csv").open(encoding="utf-8-sig", newline="") as handle:
        cases = list(csv.DictReader(handle))
    return config, cases


def reserve_user_grating_file(config: dict) -> tuple[int, Path]:
    data_root = Path(str(config["zemax"]["data_root_default"])).expanduser()
    directory = data_root / "DLL" / "Diffractive"
    if RESERVATION_LOG.exists():
        try:
            saved = json.loads(RESERVATION_LOG.read_text(encoding="utf-8"))
            path = Path(saved["path"])
            if saved.get("project_root") == str(ROOT) and path.parent == directory:
                return int(saved["file_number"]), path
        except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
            pass
    directory.mkdir(parents=True, exist_ok=True)
    for number in config["zemax"]["reserved_user_file_numbers"]:
        path = directory / f"user_grating_data_{int(number):02d}.txt"
        if not path.exists():
            RESERVATION_LOG.parent.mkdir(parents=True, exist_ok=True)
            RESERVATION_LOG.write_text(json.dumps({
                "project_root": str(ROOT),
                "file_number": int(number),
                "path": str(path),
                "reserved_at": datetime.now(timezone.utc).isoformat(),
                "note": "Created by the authorized experiment runner; not a Zemax proprietary binary.",
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            return int(number), path
    raise RuntimeError("All reserved Zemax user-grating file numbers 91-99 are occupied")


def _case_zones(case: dict) -> list[tuple[str, float]]:
    if case["case_type"] == "dual_zone":
        return [("zone1", float(case["theta1_deg"])), ("zone2", float(case["theta2_deg"]))]
    if case["case_type"] == "flat_al":
        return [("single", 0.0)]
    return [("zone1", float(case["theta1_deg"]))]


def _matlab_wavelengths(case: dict, tag: str = "production") -> list[float] | None:
    for zone, _ in _case_zones(case):
        if tag == "production":
            path = ROOT / "results" / "raw" / "matlab" / f"{case['case_id']}_{zone}.csv"
        else:
            path = ROOT / "results" / "raw" / "matlab" / "sweeps" / f"{case['case_id']}_{zone}_{tag}.csv"
        if path.exists():
            frame = pd.read_csv(path)
            if "wavelength_nm" in frame:
                return sorted(frame["wavelength_nm"].dropna().unique().astype(float).tolist())
    return None


def _raw_path(case_id: str, zone: str, tag: str) -> Path:
    if tag == "production":
        return RAW_DIR / f"{case_id}_{zone}.csv"
    return RAW_DIR / "sweeps" / f"{case_id}_{zone}_{tag}.csv"


def _write_request(
    case: dict,
    zone: str,
    theta: float,
    wavelengths: list[float],
    config: dict,
    order: int,
    layers: int,
    termination: float,
    file_number: int,
    user_file: Path,
    tag: str,
) -> tuple[Path, Path, Path]:
    table = load_material_table(ROOT / config["paths"]["material_csv"])
    p = period_um(float(case["line_density_per_mm"]))
    profiles = []
    for wavelength in wavelengths:
        n_complex = interpolate_al_index(table, wavelength)
        profile = build_profile(float(case["line_density_per_mm"]), theta, layers, termination, n_complex.real, -n_complex.imag)
        profiles.append({
            "wavelength_nm": wavelength,
            "n": n_complex.real,
            "k": -n_complex.imag,
            "user_grating_text": __import__("grating_profile").user_grating_text(profile),
        })
    token = f"{case['case_id']}_{zone}_{tag}_{order}_{layers}_{int(round(termination*1000))}".replace("/", "_")
    request_path = SCRATCH_DIR / f"{token}.json"
    segment_csv = RAW_DIR / "segments" / f"{token}.csv"
    metadata_json = RAW_DIR / "metadata" / f"{token}.json"
    zrd_directory = SCRATCH_DIR / "zrd" / token
    request_path.parent.mkdir(parents=True, exist_ok=True)
    request = {
        "case_id": case["case_id"], "zone": zone, "line_density_per_mm": float(case["line_density_per_mm"]),
        "period_um": p, "blaze_angle_deg": theta, "incidence_angle_deg": float(case["inc_angle_deg"]),
        "incidence_l": float(np.sin(np.deg2rad(float(case["inc_angle_deg"])))),
        "incidence_n": float(np.cos(np.deg2rad(float(case["inc_angle_deg"])))),
        "fourier_max_order": order, "layer_count": layers, "termination_um": termination,
        "file_number": file_number, "user_grating_file": str(user_file), "profiles": profiles,
        "segment_csv": str(segment_csv), "metadata_json": str(metadata_json),
        "zrd_directory": str(zrd_directory), "trace_token": token,
        "template_file": str(SCRATCH_DIR / "rcwa_nsc_template.zos"),
        "source_type": str(config.get("zemax", {}).get("source_type", "rectangle")),
        "source_tilt_y": float(config.get("zemax", {}).get("source_tilt_y", 0.0)),
        "retain_zrd": bool(config["execution"].get("retain_zrd", False)),
        "zemax_install_dir": str(config["zemax"]["install_dir_default"]),
        "zemax_data_root": str(Path(str(config["zemax"]["data_root_default"])).expanduser()),
    }
    # Windows PowerShell 5.1 treats a UTF-8 file without BOM as the legacy
    # system code page. Keep the BOM so non-ASCII workspace paths survive the
    # ZOS-API host unchanged.
    request_path.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8-sig")
    return request_path, segment_csv, metadata_json


def _run_api(request_path: Path, token: str) -> tuple[Path, Path]:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    stdout_path = LOG_DIR / f"{token}.stdout.txt"
    stderr_path = LOG_DIR / f"{token}.stderr.txt"
    powershell = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
    command = [powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "src" / "zemax_runner.ps1"), "-InputJson", str(request_path)]
    completed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    stdout_path.write_text(completed.stdout or "", encoding="utf-8")
    stderr_path.write_text(completed.stderr or "", encoding="utf-8")
    if completed.returncode != 0:
        raise RuntimeError(f"Zemax API failed with exit={completed.returncode}; see {stderr_path}")
    return stdout_path, stderr_path


def _segment_candidates(segments: pd.DataFrame, wavelength: float, grating_object: int = 2) -> pd.DataFrame:
    frame = segments.copy()
    if frame.empty:
        return frame
    frame["status"] = frame["status"].astype(str)
    # The grating marker segment is attached to the grating object, while the
    # actual split rays are terminated at the next object (or at the NSC
    # boundary) and carry the status token DiffractedFrom.
    child = frame[frame.status.str.contains("DiffractedFrom", case=False, na=False)].copy()
    if child.empty:
        child = frame[frame.hit_object.astype(int) == grating_object].copy()
    accepted = {"Diffracted", "Reflected", "Transmitted", "TIR", "OrdinaryRay"}
    if child.empty:
        child = frame[frame.status.str.lower().ne("parent")].copy()
    if child.empty:
        return child
    child["intensity"] = pd.to_numeric(child["intensity"], errors="coerce").fillna(0.0)
    child["direction_n"] = pd.to_numeric(child["direction_n"], errors="coerce")
    # Do not collapse by ray_number: SplitNSCRays stores all diffraction orders
    # under the same parent ray number.
    return child


def _convert_segments(
    case: dict,
    zone: str,
    theta: float,
    wavelengths: list[float],
    segments: pd.DataFrame,
    order: int,
    layers: int,
    termination: float,
    file_number: int,
    metadata_json: Path,
) -> pd.DataFrame:
    p = period_um(float(case["line_density_per_mm"]))
    output_rows: list[dict] = []
    mapping_residuals: list[float] = []
    for wavelength in wavelengths:
        current = segments[np.isclose(segments["wavelength_nm"].astype(float), wavelength, atol=1e-6)]
        child = _segment_candidates(current, wavelength)
        # The project-local UDO template is flipped 180 degrees about X so
        # Face 1 is the illuminated face. In this global convention the
        # reflected branch has n>0 and the transmitted branch n<0.
        reflection = child[child["direction_n"] > 1e-9].copy()
        transmission = child[child["direction_n"] < -1e-9].copy()
        r_total = float(reflection["intensity"].sum())
        t_total = float(transmission["intensity"].sum())
        grouped: dict[int, list[pd.Series]] = {}
        for _, item in reflection.iterrows():
            mapped, residual, _ = map_direction_to_order(
                float(item.direction_l), float(item.direction_m), float(item.direction_n),
                float(case["inc_angle_deg"]), wavelength, p,
            )
            mapping_residuals.append(abs(residual))
            grouped.setdefault(mapped, []).append(item)
        for optical_order in range(-order, order + 1):
            items = grouped.get(optical_order, [])
            efficiency = float(sum(float(item.intensity) for item in items))
            representative = items[0] if items else None
            output_rows.append({
                "solver": "zemax_user_rcwa", "case_id": case["case_id"], "zone": zone,
                "wavelength_nm": wavelength, "line_density_per_mm": float(case["line_density_per_mm"]),
                "period_um": p, "blaze_angle_deg": theta, "incidence_angle_deg": float(case["inc_angle_deg"]),
                "polarization": "TE", "fourier_max_order": order, "layer_count": layers,
                "termination_um": termination, "diffraction_order": optical_order,
                "efficiency": max(0.0, efficiency), "r_total": max(0.0, r_total), "t_total": max(0.0, t_total),
                "absorptance": 1.0 - r_total - t_total, "passivity_excess": max(r_total + t_total - 1.0, 0.0),
                "direction_l": float(representative.direction_l) if representative is not None else np.nan,
                "direction_m": float(representative.direction_m) if representative is not None else np.nan,
                "direction_n": float(representative.direction_n) if representative is not None else np.nan,
                "status": "ok" if not child.empty else "failed",
                "message": (
                    f"file_number={file_number}; child_rays={len(child)}; "
                    f"transmission_rays={len(transmission)}; max_direction_mapping_residual={max(mapping_residuals, default=np.nan):.6g}; "
                    f"zrd_segments={metadata_json.relative_to(ROOT).as_posix()}"
                ),
            })
    return pd.DataFrame(output_rows, columns=RAW_COLUMNS)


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
    file_number, user_file = reserve_user_grating_file(config)
    wavelengths = _matlab_wavelengths(case)
    if wavelengths is None:
        wavelengths = wavelength_grid(float(case["wavelength_start_nm"]), float(case["wavelength_stop_nm"]), float(case["wavelength_step_nm"]))
    frames: dict[str, pd.DataFrame] = {}
    outputs: list[Path] = []
    for zone, theta in _case_zones(case):
        output = _raw_path(case["case_id"], zone, tag)
        if resume and tag == "production" and output.exists() and output.stat().st_size > 0:
            frame = pd.read_csv(output)
            if set(RAW_COLUMNS).issubset(frame.columns) and len(frame) > 0:
                frames[zone] = frame[RAW_COLUMNS]
                outputs.append(output)
                continue
        request_path, segment_csv, metadata_json = _write_request(case, zone, theta, wavelengths, config, order, layers, termination, file_number, user_file, tag)
        _run_api(request_path, request_path.stem)
        if not segment_csv.exists():
            raise RuntimeError(f"Zemax API completed without segment evidence: {segment_csv}")
        segments = pd.read_csv(segment_csv)
        frame = _convert_segments(case, zone, theta, wavelengths, segments, order, layers, termination, file_number, metadata_json)
        output.parent.mkdir(parents=True, exist_ok=True)
        frame.to_csv(output, index=False)
        frames[zone] = frame
        outputs.append(output)
    if case["case_type"] == "dual_zone":
        weighted = _weighted_rows(case, frames["zone1"], frames["zone2"])
        output = _raw_path(case["case_id"], "weighted", tag)
        output.parent.mkdir(parents=True, exist_ok=True)
        weighted.to_csv(output, index=False)
        outputs.append(output)
    reservation = json.loads(RESERVATION_LOG.read_text(encoding="utf-8")) if RESERVATION_LOG.exists() else {}
    reservation.update({"last_sha256": hashlib.sha256(user_file.read_bytes()).hexdigest() if user_file.exists() else None, "last_case_id": case["case_id"], "last_updated": datetime.now(timezone.utc).isoformat()})
    RESERVATION_LOG.write_text(json.dumps(reservation, ensure_ascii=False, indent=2), encoding="utf-8")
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
