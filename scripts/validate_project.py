from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

REQUIRED_BASE = [
    "AGENT_PROMPT.md",
    "README.md",
    "configs/experiment_config.yaml",
    "configs/local_paths.example.yaml",
    "configs/validation_cases.csv",
    "data/materials/Al_Rakic_BB_400_1700nm.csv",
    "matlab/RCWA_Engine_Config.m",
    "docs/methodology.md",
    "docs/acceptance_criteria.md",
    "docs/result_schema.md",
    "scripts/check_environment.ps1",
]

REQUIRED_FINAL = [
    "src/zemax_runner.py",
    "src/grating_profile.py",
    "src/run_matlab_reference.py",
    "src/compare_solvers.py",
    "src/run_experiment.py",
    "results/processed/solver_comparison.csv",
    "results/processed/convergence_summary.csv",
    "results/processed/case_metrics.csv",
    "results/processed/failure_registry.csv",
    "logs/environment_check.json",
    "reports/final_report.md",
    "reports/paper_method_validation_zh.md",
    "experiment_manifest.json",
]

CASE_COLUMNS = {
    "case_id",
    "case_type",
    "line_density_per_mm",
    "w1",
    "theta1_deg",
    "theta2_deg",
    "inc_angle_deg",
    "wavelength_start_nm",
    "wavelength_stop_nm",
    "wavelength_step_nm",
    "enabled",
    "notes",
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def check_material(errors: list[str], summary: dict[str, object]) -> None:
    path = ROOT / "data/materials/Al_Rakic_BB_400_1700nm.csv"
    if not path.exists():
        return
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if not rows or set(rows[0]) != {"wavelength_nm", "n", "k"}:
        errors.append("Material CSV must contain exactly wavelength_nm,n,k")
        return
    wavelengths = [float(row["wavelength_nm"]) for row in rows]
    n_values = [float(row["n"]) for row in rows]
    k_values = [float(row["k"]) for row in rows]
    if wavelengths[0] != 400 or wavelengths[-1] != 1700:
        errors.append("Material wavelength range must be 400-1700 nm")
    if any(b <= a for a, b in zip(wavelengths, wavelengths[1:])):
        errors.append("Material wavelengths must be strictly increasing")
    if any(value <= 0 for value in n_values + k_values):
        errors.append("Material n and k values must be positive; solver applies n-i*k")
    summary["material_rows"] = len(rows)
    summary["material_sha256"] = sha256(path)


def check_cases(errors: list[str], summary: dict[str, object]) -> None:
    path = ROOT / "configs/validation_cases.csv"
    if not path.exists():
        return
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    missing = CASE_COLUMNS - set(rows[0] if rows else [])
    if missing:
        errors.append(f"Validation case table is missing columns: {sorted(missing)}")
        return
    ids = [row["case_id"] for row in rows]
    if len(ids) != len(set(ids)):
        errors.append("case_id values must be unique")
    enabled = [row for row in rows if row["enabled"].strip().lower() in {"1", "true", "yes"}]
    if not enabled:
        errors.append("At least one validation case must be enabled")
    for row in enabled:
        density = float(row["line_density_per_mm"])
        weight = float(row["w1"])
        if not 100 <= density <= 1200:
            errors.append(f"{row['case_id']}: line density is outside 100-1200 /mm")
        if not 0 <= weight <= 1:
            errors.append(f"{row['case_id']}: w1 is outside 0-1")
    summary["case_count"] = len(rows)
    summary["enabled_case_count"] = len(enabled)


def check_forbidden(errors: list[str]) -> None:
    forbidden = {".dll", ".exe", ".msi", ".lic", ".zrd"}
    for path in ROOT.rglob("*"):
        if path.is_file() and path.suffix.lower() in forbidden:
            errors.append(f"Forbidden proprietary/large artifact present: {path.relative_to(ROOT)}")


def check_final(errors: list[str], summary: dict[str, object]) -> None:
    for relative in REQUIRED_FINAL:
        path = ROOT / relative
        if not path.exists() or path.stat().st_size == 0:
            errors.append(f"Missing or empty final artifact: {relative}")
    figure_png = list((ROOT / "figures").glob("*.png"))
    figure_svg = list((ROOT / "figures").glob("*.svg"))
    matlab_raw = list((ROOT / "results/raw/matlab").glob("*.csv"))
    zemax_raw = list((ROOT / "results/raw/zemax").glob("*.csv"))
    tests = list((ROOT / "tests").glob("test_*.py"))
    if not figure_png or not figure_svg:
        errors.append("Final figures must include at least one PNG and one SVG")
    if not matlab_raw or not zemax_raw:
        errors.append("Final results must include raw MATLAB and Zemax CSV files")
    if not tests:
        errors.append("Final project must include automated tests under tests/test_*.py")
    manifest_path = ROOT / "experiment_manifest.json"
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            for key in ("experiment_name", "software", "inputs", "execution", "artifacts", "conclusion_status"):
                if key not in manifest:
                    errors.append(f"experiment_manifest.json is missing key: {key}")
        except json.JSONDecodeError as exc:
            errors.append(f"experiment_manifest.json is invalid JSON: {exc}")
    summary["figure_png_count"] = len(figure_png)
    summary["figure_svg_count"] = len(figure_svg)
    summary["raw_matlab_csv_count"] = len(matlab_raw)
    summary["raw_zemax_csv_count"] = len(zemax_raw)
    summary["test_file_count"] = len(tests)


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate the Zemax-RCWA experiment package")
    parser.add_argument("--final", action="store_true", help="also require completed experiment artifacts")
    args = parser.parse_args()

    errors: list[str] = []
    summary: dict[str, object] = {"project_root": str(ROOT), "final_mode": args.final}
    for relative in REQUIRED_BASE:
        path = ROOT / relative
        if not path.exists() or path.stat().st_size == 0:
            errors.append(f"Missing or empty required file: {relative}")
    check_material(errors, summary)
    check_cases(errors, summary)
    check_forbidden(errors)
    if args.final:
        check_final(errors, summary)

    summary["ok"] = not errors
    summary["errors"] = errors
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
