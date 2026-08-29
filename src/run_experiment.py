"""Orchestrate reproducible solver runs and hand off to the final auditor.

The feasible route uses the restartable Zemax chunk runner so a long native
RCWA trace does not turn a completed prefix into an apparently complete
spectrum.  The registered production route remains available explicitly, but
its completion status is always determined from the output audit.
"""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import platform
from pathlib import Path
import subprocess
import sys

import pandas as pd
import yaml


ROOT = Path(__file__).resolve().parents[1]
FAILURE_COLUMNS = [
    "timestamp", "stage", "solver", "case_id", "zone", "wavelength_nm", "error_type",
    "message", "retry_count", "resolved", "evidence_path",
]


def _load() -> tuple[dict, list[dict]]:
    config = yaml.safe_load((ROOT / "configs" / "experiment_config.yaml").read_text(encoding="utf-8"))
    with (ROOT / "configs" / "validation_cases.csv").open(encoding="utf-8-sig", newline="") as handle:
        cases = list(csv.DictReader(handle))
    return config, cases


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _failure(stage: str, solver: str, message: str, evidence: str = "", case_id: str = "", zone: str = "") -> dict:
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(), "stage": stage, "solver": solver,
        "case_id": case_id, "zone": zone, "wavelength_nm": "", "error_type": "external_or_runtime",
        "message": message, "retry_count": 0, "resolved": False, "evidence_path": evidence,
    }


def _run(command: list[str], stage: str, solver: str, failures: list[dict]) -> bool:
    log_dir = ROOT / "logs" / "orchestrator"
    log_dir.mkdir(parents=True, exist_ok=True)
    token = f"{stage}_{solver}_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    completed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    stdout_path = log_dir / f"{token}.stdout.txt"
    stderr_path = log_dir / f"{token}.stderr.txt"
    stdout_path.write_text(completed.stdout or "", encoding="utf-8")
    stderr_path.write_text(completed.stderr or "", encoding="utf-8")
    if completed.returncode != 0:
        failures.append(_failure(stage, solver, f"exit={completed.returncode}; see {stderr_path}", str(stderr_path)))
        return False
    return True


def _write_failures(rows: list[dict]) -> None:
    path = ROOT / "logs" / "failure_registry.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows, columns=FAILURE_COLUMNS).to_csv(path, index=False)


def _build_convergence_points() -> None:
    """Record genuinely available sweep points without inventing unavailable ones.

    Full high-order Zemax scans are intentionally not auto-expanded here: a
    single high-order point is an external-runtime operation, and the runner
    must never relabel a lower-order point as the requested production result.
    """
    rows: list[dict] = []
    for solver, directory in (("matlab_rcwa", ROOT / "results" / "raw" / "matlab"), ("zemax_user_rcwa", ROOT / "results" / "raw" / "zemax")):
        for path in sorted(directory.glob("*.csv")):
            try:
                frame = pd.read_csv(path)
            except (OSError, pd.errors.ParserError):
                continue
            required = {"case_id", "zone", "wavelength_nm", "diffraction_order", "efficiency", "fourier_max_order", "layer_count", "termination_um"}
            if not required.issubset(frame.columns):
                continue
            target = frame[frame["diffraction_order"].astype(int).eq(-1)].copy()
            if target.empty:
                continue
            target = target.sort_values("wavelength_nm")
            peak = target.loc[target["efficiency"].astype(float).idxmax()]
            setting = f"M{int(peak.fourier_max_order)}_N{int(peak.layer_count)}_T{float(peak.termination_um) if pd.notna(peak.termination_um) else 'NA'}"
            rows.append({
                "solver": solver, "case_id": peak.case_id, "zone": peak.zone,
                "sweep_type": "baseline_available", "setting": setting,
                "setting_numeric": float(peak.fourier_max_order),
                "target_wavelength_nm": float(peak.wavelength_nm), "target_efficiency": float(peak.efficiency),
            })
    output = ROOT / "results" / "processed" / "convergence_points.csv"
    output.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(output, index=False)


def _manifest(config: dict, cases: list[dict], failures: list[dict], command: list[str], mode: str) -> None:
    material = ROOT / config["paths"]["material_csv"]
    inputs = {str(path.relative_to(ROOT)): _sha256(path) for path in [material, ROOT / config["paths"]["case_table"], ROOT / "configs/experiment_config.yaml"]}
    artifacts: dict[str, str] = {}
    for directory in [ROOT / "results/raw/matlab", ROOT / "results/raw/zemax", ROOT / "results/processed", ROOT / "figures", ROOT / "reports"]:
        if directory.exists():
            for path in directory.rglob("*"):
                if path.is_file() and path.suffix.lower() not in {".zrd", ".dll", ".exe"}:
                    artifacts[str(path.relative_to(ROOT))] = _sha256(path)
    manifest = {
        "experiment_name": config["project"]["name"],
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "local_time": datetime.now().astimezone().isoformat(),
        "host": {"platform": platform.platform(), "python": platform.python_version()},
        "software": {"python": sys.version, "matlab": "see logs/environment_check.json", "opticstudio": "see logs/environment_check.json"},
        "inputs": inputs, "configuration": config, "execution": {"mode": mode, "command": command, "resume": config["execution"]["resume"]},
        "case_count": len(cases), "enabled_case_count": sum(row["enabled"].lower() in {"1", "true", "yes"} for row in cases),
        "failure_count": len(failures), "artifacts": artifacts,
        "conclusion_status": "blocked_or_partial" if failures else "completed_pending_acceptance",
    }
    (ROOT / "experiment_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-id", default=None)
    parser.add_argument("--feasible", action="store_true", help="run the measured feasible M=10,N=25 route; production config remains recorded in YAML")
    parser.add_argument("--skip-convergence", action="store_true")
    parser.add_argument("--no-resume", action="store_true")
    args = parser.parse_args()
    config, cases = _load()
    failures: list[dict] = []
    py = sys.executable
    order = 10 if args.feasible else int(config["convergence"]["production_fourier_order"])
    layers = 25 if args.feasible else int(config["convergence"]["production_layer_count"])
    tag = "production"
    common = (["--case-id", args.case_id] if args.case_id else []) + (["--no-resume"] if args.no_resume else [])
    matlab_cmd = [py, str(ROOT / "src/run_matlab_reference.py"), "--order", str(order), "--layers", str(layers), "--tag", tag] + common
    if args.feasible:
        zemax_cmd = [py, str(ROOT / "src/run_zemax_chunked.py"), "--order", str(order), "--layers", str(layers), "--termination", str(config["convergence"]["production_termination_um"]), "--chunk-size", "5"] + common
    else:
        zemax_cmd = [py, str(ROOT / "src/zemax_runner.py"), "--order", str(order), "--layers", str(layers), "--termination", str(config["convergence"]["production_termination_um"]), "--tag", tag] + common
    _run(matlab_cmd, "production", "matlab_rcwa", failures)
    _run(zemax_cmd, "production", "zemax_user_rcwa", failures)
    if not args.skip_convergence and not (ROOT / "results/processed/convergence_points.csv").exists():
        _build_convergence_points()
    compare_cmd = [py, str(ROOT / "src/compare_solvers.py"), "--json"]
    _run(compare_cmd, "comparison", "comparison", failures)
    # Keep the canonical failure registry under the control of the finalizer;
    # writing an empty orchestrator list here would erase historical runtime
    # evidence before it can be merged with the current comparison audit.
    finalize_cmd = [py, str(ROOT / "src/finalize_experiment.py")]
    _run(finalize_cmd, "finalization", "audit", failures)
    print(json.dumps({"order": order, "layers": layers, "failure_count": len(failures), "mode": "feasible_low_order" if args.feasible else "registered_production"}, ensure_ascii=False))
    return 0 if not failures else 2


if __name__ == "__main__":
    raise SystemExit(main())
