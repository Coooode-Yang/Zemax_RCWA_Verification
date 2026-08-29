"""Align the independent MATLAB and Zemax raw records and make audit plots."""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import yaml

from grating_profile import period_um, rayleigh_anomaly


ROOT = Path(__file__).resolve().parents[1]
COMPARISON_COLUMNS = [
    "case_id", "zone", "wavelength_nm", "eta_matlab", "eta_zemax", "abs_error", "rel_error",
    "near_rayleigh_anomaly", "matlab_converged", "zemax_converged", "status",
]
METRIC_COLUMNS = [
    "case_id", "zone", "n_points", "n_valid", "mae", "rmse", "abs_error_p95",
    "max_abs_error", "max_abs_error_away_from_anomaly", "peak_wavelength_matlab_nm",
    "peak_wavelength_zemax_nm", "peak_shift_nm", "acceptance_pass",
]
CONVERGENCE_COLUMNS = [
    "solver", "case_id", "zone", "sweep_type", "setting", "reference_setting",
    "max_abs_change", "rmse_change", "converged", "notes",
]
FAILURE_COLUMNS = [
    "timestamp", "stage", "solver", "case_id", "zone", "wavelength_nm", "error_type",
    "message", "retry_count", "resolved", "evidence_path",
]


def _load() -> tuple[dict, list[dict]]:
    config = yaml.safe_load((ROOT / "configs" / "experiment_config.yaml").read_text(encoding="utf-8"))
    with (ROOT / "configs" / "validation_cases.csv").open(encoding="utf-8-sig", newline="") as handle:
        cases = list(csv.DictReader(handle))
    return config, cases


def _read_raw(solver_dir: Path) -> pd.DataFrame:
    frames: list[pd.DataFrame] = []
    for path in sorted(solver_dir.glob("*.csv")):
        try:
            frame = pd.read_csv(path)
        except (OSError, pd.errors.ParserError):
            continue
        if {"case_id", "zone", "wavelength_nm", "diffraction_order", "efficiency"}.issubset(frame.columns):
            frames.append(frame)
    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames, ignore_index=True)
    out["wavelength_nm"] = pd.to_numeric(out["wavelength_nm"], errors="coerce")
    out["diffraction_order"] = pd.to_numeric(out["diffraction_order"], errors="coerce").astype("Int64")
    out["efficiency"] = pd.to_numeric(out["efficiency"], errors="coerce")
    return out.drop_duplicates(["case_id", "zone", "wavelength_nm", "diffraction_order"], keep="last")


def _case_map(cases: list[dict]) -> dict[str, dict]:
    return {row["case_id"]: row for row in cases}


def build_comparison(config: dict, cases: list[dict], matlab: pd.DataFrame, zemax: pd.DataFrame) -> pd.DataFrame:
    key = ["case_id", "zone", "wavelength_nm", "diffraction_order"]
    # This experiment compares the registered target output only: MATLAB
    # harmonic +1 is optical order -1. Keeping all orders in raw CSV is useful
    # for audit, but would create duplicate rows in the schema that has no
    # diffraction_order column.
    if not matlab.empty:
        matlab = matlab[matlab["diffraction_order"].astype(int).eq(-1)].copy()
    if not zemax.empty:
        zemax = zemax[zemax["diffraction_order"].astype(int).eq(-1)].copy()
    if matlab.empty and zemax.empty:
        return pd.DataFrame(columns=COMPARISON_COLUMNS)
    left = matlab[key + ["efficiency", "status"]].rename(columns={"efficiency": "eta_matlab", "status": "matlab_status"}) if not matlab.empty else pd.DataFrame(columns=key + ["eta_matlab", "matlab_status"])
    right = zemax[key + ["efficiency", "status"]].rename(columns={"efficiency": "eta_zemax", "status": "zemax_status"}) if not zemax.empty else pd.DataFrame(columns=key + ["eta_zemax", "zemax_status"])
    merged = left.merge(right, on=key, how="outer")
    threshold = float(config["acceptance"]["minimum_reference_efficiency_for_relative_error"])
    order_min = -int(config["convergence"]["zemax_max_order_cap"])
    order_max = int(config["convergence"]["zemax_max_order_cap"])
    case_by_id = _case_map(cases)
    anomalies: list[bool] = []
    for row in merged.itertuples(index=False):
        case = case_by_id.get(row.case_id)
        if case is None:
            anomalies.append(False)
            continue
        anomalies.append(rayleigh_anomaly(
            float(case["inc_angle_deg"]), float(row.wavelength_nm),
            period_um(float(case["line_density_per_mm"])), order_min, order_max,
        ))
    merged["near_rayleigh_anomaly"] = anomalies
    merged["abs_error"] = (merged["eta_matlab"] - merged["eta_zemax"]).abs()
    merged["rel_error"] = merged["abs_error"] / merged["eta_matlab"].abs().where(merged["eta_matlab"].abs() >= threshold)
    merged["matlab_converged"] = merged["matlab_status"].fillna("").astype(str).eq("ok")
    merged["zemax_converged"] = merged["zemax_status"].fillna("").astype(str).eq("ok")

    def row_status(row: pd.Series) -> str:
        if pd.isna(row.get("eta_matlab")):
            return "missing_matlab"
        if pd.isna(row.get("eta_zemax")):
            return "missing_zemax"
        if not bool(row["matlab_converged"]):
            return "matlab_not_converged"
        if not bool(row["zemax_converged"]):
            return "zemax_not_converged"
        return "ok"

    merged["status"] = merged.apply(row_status, axis=1)
    return merged[COMPARISON_COLUMNS].sort_values(["case_id", "zone", "wavelength_nm"]).reset_index(drop=True)


def _peak(frame: pd.DataFrame, value: str) -> float:
    valid = frame.dropna(subset=[value])
    if valid.empty:
        return float("nan")
    idx = valid[value].astype(float).idxmax()
    return float(valid.loc[idx, "wavelength_nm"])


def build_metrics(config: dict, comparison: pd.DataFrame) -> pd.DataFrame:
    rows: list[dict] = []
    max_allowed = float(config["acceptance"]["cross_solver_abs_error_max_away_from_anomaly"])
    p95_allowed = float(config["acceptance"]["cross_solver_abs_error_p95_max"])
    rmse_allowed = float(config["acceptance"]["cross_solver_rmse_max"])
    for (case_id, zone), group in comparison.groupby(["case_id", "zone"], dropna=False):
        valid = group.dropna(subset=["eta_matlab", "eta_zemax", "abs_error"]).copy()
        errors = valid["abs_error"].astype(float).to_numpy()
        away = valid.loc[~valid["near_rayleigh_anomaly"], "abs_error"].astype(float).to_numpy()
        mae = float(np.mean(np.abs(errors))) if len(errors) else float("nan")
        rmse = float(np.sqrt(np.mean(errors**2))) if len(errors) else float("nan")
        p95 = float(np.percentile(np.abs(errors), 95)) if len(errors) else float("nan")
        max_error = float(np.max(np.abs(errors))) if len(errors) else float("nan")
        max_away = float(np.max(np.abs(away))) if len(away) else float("nan")
        peak_m = _peak(group, "eta_matlab")
        peak_z = _peak(group, "eta_zemax")
        shift = abs(peak_m - peak_z) if np.isfinite(peak_m) and np.isfinite(peak_z) else float("nan")
        passed = bool(
            len(valid) > 0 and np.isfinite(rmse) and rmse <= rmse_allowed
            and np.isfinite(p95) and p95 <= p95_allowed
            and (not np.isfinite(max_away) or max_away <= max_allowed)
            and valid["matlab_converged"].all() and valid["zemax_converged"].all()
        )
        rows.append({
            "case_id": case_id, "zone": zone, "n_points": len(group), "n_valid": len(valid),
            "mae": mae, "rmse": rmse, "abs_error_p95": p95, "max_abs_error": max_error,
            "max_abs_error_away_from_anomaly": max_away,
            "peak_wavelength_matlab_nm": peak_m, "peak_wavelength_zemax_nm": peak_z,
            "peak_shift_nm": shift, "acceptance_pass": passed,
        })
    return pd.DataFrame(rows, columns=METRIC_COLUMNS)


def _load_failure_registry() -> pd.DataFrame:
    path = ROOT / "logs" / "failure_registry.csv"
    if not path.exists():
        return pd.DataFrame(columns=FAILURE_COLUMNS)
    try:
        frame = pd.read_csv(path)
    except (OSError, pd.errors.ParserError):
        return pd.DataFrame(columns=FAILURE_COLUMNS)
    for col in FAILURE_COLUMNS:
        if col not in frame:
            frame[col] = ""
    return frame[FAILURE_COLUMNS]


def build_convergence() -> pd.DataFrame:
    path = ROOT / "results" / "processed" / "convergence_points.csv"
    if not path.exists():
        return pd.DataFrame(columns=CONVERGENCE_COLUMNS)
    points = pd.read_csv(path)
    required = {"solver", "case_id", "zone", "sweep_type", "setting", "target_efficiency"}
    if not required.issubset(points.columns):
        return pd.DataFrame(columns=CONVERGENCE_COLUMNS)
    rows: list[dict] = []
    limit = 1e-3
    for (solver, case_id, zone, sweep_type), group in points.groupby(["solver", "case_id", "zone", "sweep_type"]):
        group = group.sort_values("setting_numeric") if "setting_numeric" in group else group
        ref = group.iloc[-1]
        for _, current in group.iterrows():
            delta = abs(float(current.target_efficiency) - float(ref.target_efficiency))
            rows.append({
                "solver": solver, "case_id": case_id, "zone": zone, "sweep_type": sweep_type,
                "setting": current.setting, "reference_setting": ref.setting,
                "max_abs_change": delta, "rmse_change": delta,
                "converged": bool(delta <= limit) if len(group) > 1 else False,
                "notes": "single available setting; convergence is unverified" if len(group) == 1 else "last setting is the reference; threshold is the pre-registered 1e-3",
            })
    return pd.DataFrame(rows, columns=CONVERGENCE_COLUMNS)


def _plot(comparison: pd.DataFrame, metrics: pd.DataFrame) -> None:
    figures = ROOT / "figures"
    figures.mkdir(parents=True, exist_ok=True)
    target = comparison[comparison["status"].eq("ok")].copy()
    if not target.empty:
        fig, ax = plt.subplots(figsize=(9, 5.2))
        shown = 0
        for (case_id, zone), group in target.groupby(["case_id", "zone"]):
            if shown >= 6:
                break
            group = group.sort_values("wavelength_nm")
            label = f"{case_id}/{zone}"
            ax.plot(group.wavelength_nm, group.eta_matlab, lw=1.1, label=f"MATLAB {label}")
            ax.plot(group.wavelength_nm, group.eta_zemax, "--", lw=1.0, label=f"Zemax {label}")
            shown += 1
        ax.set(xlabel="Wavelength (nm)", ylabel="Target-order efficiency", title="MATLAB–Zemax target-order comparison")
        ax.grid(alpha=0.25)
        ax.legend(fontsize=7, ncol=2)
        fig.tight_layout()
        fig.savefig(figures / "comparison_target_efficiency.png", dpi=180)
        fig.savefig(figures / "comparison_target_efficiency.svg")
        plt.close(fig)

        fig, ax = plt.subplots(figsize=(9, 4.5))
        for (case_id, zone), group in target.groupby(["case_id", "zone"]):
            if shown >= 12:
                break
            group = group.sort_values("wavelength_nm")
            ax.plot(group.wavelength_nm, group.abs_error, lw=0.9, label=f"{case_id}/{zone}")
            shown += 1
        ax.axhline(0.02, color="tab:red", ls="--", lw=0.9, label="away-anomaly limit")
        ax.set(xlabel="Wavelength (nm)", ylabel="Absolute efficiency error", title="Cross-solver absolute error")
        ax.grid(alpha=0.25)
        ax.legend(fontsize=7, ncol=3)
        fig.tight_layout()
        fig.savefig(figures / "comparison_absolute_error.png", dpi=180)
        fig.savefig(figures / "comparison_absolute_error.svg")
        plt.close(fig)
    else:
        # An explicit diagnostic figure is preferable to a fabricated curve
        # when an external solver has not produced records.
        fig, ax = plt.subplots(figsize=(8, 4))
        ax.text(0.5, 0.5, "No aligned solver points", ha="center", va="center")
        ax.set_axis_off()
        fig.savefig(figures / "comparison_status.png", dpi=160)
        fig.savefig(figures / "comparison_status.svg")
        plt.close(fig)


def run() -> dict[str, object]:
    config, cases = _load()
    processed = ROOT / "results" / "processed"
    processed.mkdir(parents=True, exist_ok=True)
    matlab = _read_raw(ROOT / "results" / "raw" / "matlab")
    zemax = _read_raw(ROOT / "results" / "raw" / "zemax")
    comparison = build_comparison(config, cases, matlab, zemax)
    metrics = build_metrics(config, comparison)
    convergence = build_convergence()
    failures = _load_failure_registry()
    comparison.to_csv(processed / "solver_comparison.csv", index=False)
    metrics.to_csv(processed / "case_metrics.csv", index=False)
    convergence.to_csv(processed / "convergence_summary.csv", index=False)
    failures.to_csv(processed / "failure_registry.csv", index=False)
    _plot(comparison, metrics)
    summary = {
        "comparison_rows": int(len(comparison)), "metric_rows": int(len(metrics)),
        "convergence_rows": int(len(convergence)), "failure_rows": int(len(failures)),
        "valid_rows": int(comparison["status"].eq("ok").sum()) if not comparison.empty else 0,
        "all_case_metrics_pass": bool(metrics["acceptance_pass"].all()) if not metrics.empty else False,
    }
    (processed / "comparison_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print a machine-readable summary")
    args = parser.parse_args()
    result = run()
    print(json.dumps(result, ensure_ascii=False) if args.json else result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
