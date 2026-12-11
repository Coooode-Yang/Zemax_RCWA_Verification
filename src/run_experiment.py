"""Orchestrate reproducible MATLAB/Zemax RCWA solver runs and comparison."""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

import yaml


ROOT = Path(__file__).resolve().parents[1]


def _load() -> tuple[dict, list[dict]]:
    config = yaml.safe_load((ROOT / "configs" / "experiment_config.yaml").read_text(encoding="utf-8"))
    with (ROOT / "configs" / "validation_cases.csv").open(encoding="utf-8-sig", newline="") as handle:
        cases = list(csv.DictReader(handle))
    return config, cases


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
        failures.append({
            "stage": stage,
            "solver": solver,
            "returncode": completed.returncode,
            "stderr_log": str(stderr_path.relative_to(ROOT).as_posix()),
        })
        return False
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-id", default=None)
    parser.add_argument("--feasible", action="store_true", help="run the measured feasible M=10,N=25 baseline route")
    parser.add_argument("--skip-convergence", action="store_true")
    parser.add_argument("--no-resume", action="store_true")
    args = parser.parse_args()
    config, _ = _load()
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
    if not args.skip_convergence:
        _run([py, str(ROOT / "src/run_convergence_sweeps.py")], "convergence", "sweeps", failures)
    _run([py, str(ROOT / "src/compare_solvers.py"), "--json"], "comparison", "comparison", failures)
    print(json.dumps({"order": order, "layers": layers, "failure_count": len(failures), "mode": "feasible_baseline" if args.feasible else "registered_production", "failures": failures}, ensure_ascii=False))
    return 0 if not failures else 2


if __name__ == "__main__":
    raise SystemExit(main())
