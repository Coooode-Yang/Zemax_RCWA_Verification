"""Finalize the current real run into auditable reports and a manifest.

This script deliberately reports the registered production configuration
separately from the completed M=10/N=25 baseline.  It never promotes a
baseline result to a production result merely because the file exists.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

import numpy as np
import pandas as pd

import zemax_runner as zr


ROOT = zr.ROOT
RAW_MATLAB = ROOT / "results" / "raw" / "matlab"
RAW_ZEMAX = ROOT / "results" / "raw" / "zemax"
PROCESSED = ROOT / "results" / "processed"
LOGS = ROOT / "logs"
SCRATCH = ROOT / "scratch" / "zemax"

BASE_ORDER = 10
BASE_LAYERS = 25
BASE_TERMINATION = 1.0
CHUNK_SIZE = 5


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def enabled(case: dict) -> bool:
    return str(case["enabled"]).strip().lower() in {"1", "true", "yes"}


def zone_rows(case: dict) -> list[tuple[str, Path, Path]]:
    case_id = case["case_id"]
    if case["case_type"] == "flat_al":
        return [("single", RAW_MATLAB / f"{case_id}_single.csv", RAW_ZEMAX / f"{case_id}_single.csv")]
    if case["case_type"] == "single_zone":
        return [("zone1", RAW_MATLAB / f"{case_id}_zone1.csv", RAW_ZEMAX / f"{case_id}_zone1.csv")]
    return [
        ("zone1", RAW_MATLAB / f"{case_id}_zone1.csv", RAW_ZEMAX / f"{case_id}_zone1.csv"),
        ("zone2", RAW_MATLAB / f"{case_id}_zone2.csv", RAW_ZEMAX / f"{case_id}_zone2.csv"),
    ]


def weighted_paths(case: dict) -> tuple[Path, Path]:
    case_id = case["case_id"]
    return RAW_MATLAB / f"{case_id}_weighted.csv", RAW_ZEMAX / f"{case_id}_weighted.csv"


def expected_wavelengths(case: dict) -> list[float]:
    wavelengths = zr._matlab_wavelengths(case)
    if wavelengths is not None:
        return [float(value) for value in wavelengths]
    return [
        float(value)
        for value in zr.wavelength_grid(
            float(case["wavelength_start_nm"]),
            float(case["wavelength_stop_nm"]),
            float(case["wavelength_step_nm"]),
        )
    ]


def load_cases(config: dict, cases: list[dict]) -> dict[str, dict]:
    return {case["case_id"]: case for case in cases if enabled(case)}


def raw_audit(cases: dict[str, dict]) -> dict[str, object]:
    files: list[dict[str, object]] = []
    for case in cases.values():
        expected = expected_wavelengths(case)
        paths = zone_rows(case)
        for zone, matlab_path, zemax_path in paths:
            for solver, path in (("matlab_rcwa", matlab_path), ("zemax_user_rcwa", zemax_path)):
                item: dict[str, object] = {
                    "solver": solver,
                    "case_id": case["case_id"],
                    "zone": zone,
                    "path": rel(path),
                    "exists": path.exists(),
                    "expected_points": len(expected),
                }
                if path.exists():
                    frame = pd.read_csv(path)
                    actual = sorted(float(value) for value in frame["wavelength_nm"].unique())
                    item["actual_points"] = len(actual)
                    item["row_count"] = len(frame)
                    item["complete"] = len(actual) == len(expected) and np.allclose(actual, expected, atol=1e-6)
                    item["baseline_parameters"] = bool(
                        frame["fourier_max_order"].astype(int).eq(BASE_ORDER).all()
                        and frame["layer_count"].astype(int).eq(BASE_LAYERS).all()
                        and np.isclose(frame["termination_um"].astype(float), BASE_TERMINATION).all()
                    )
                else:
                    item["actual_points"] = 0
                    item["row_count"] = 0
                    item["complete"] = False
                    item["baseline_parameters"] = False
                files.append(item)
        if case["case_type"] == "dual_zone":
            matlab_path, zemax_path = weighted_paths(case)
            for solver, path in (("matlab_rcwa", matlab_path), ("zemax_user_rcwa", zemax_path)):
                item = {
                    "solver": solver,
                    "case_id": case["case_id"],
                    "zone": "weighted",
                    "path": rel(path),
                    "exists": path.exists(),
                    "expected_points": len(expected),
                }
                if path.exists():
                    frame = pd.read_csv(path)
                    actual = sorted(float(value) for value in frame["wavelength_nm"].unique())
                    item["actual_points"] = len(actual)
                    item["row_count"] = len(frame)
                    item["complete"] = len(actual) == len(expected) and np.allclose(actual, expected, atol=1e-6)
                    item["baseline_parameters"] = bool(
                        frame["fourier_max_order"].astype(int).eq(BASE_ORDER).all()
                        and frame["layer_count"].astype(int).eq(BASE_LAYERS).all()
                        and np.isclose(frame["termination_um"].astype(float), BASE_TERMINATION).all()
                    )
                else:
                    item["actual_points"] = 0
                    item["row_count"] = 0
                    item["complete"] = False
                    item["baseline_parameters"] = False
                files.append(item)
    return {
        "files": files,
        "expected_file_count": len(files),
        "complete_file_count": sum(bool(item["complete"]) for item in files),
        "baseline_parameter_file_count": sum(bool(item["baseline_parameters"]) for item in files),
        "all_complete": all(bool(item["complete"]) for item in files),
    }


def chunk_request_audit(cases: dict[str, dict]) -> dict[str, object]:
    expected_groups: dict[tuple[str, str], int] = {}
    for case in cases.values():
        n_chunks = int(np.ceil(len(expected_wavelengths(case)) / CHUNK_SIZE))
        for zone, _, _ in zone_rows(case):
            expected_groups[(case["case_id"], zone)] = n_chunks
    seen: dict[tuple[str, str], list[dict[str, object]]] = {}
    pattern = re.compile(r"_chunk\d{4}_10_25_1000\.json$")
    for path in SCRATCH.glob("*.json"):
        if not pattern.search(path.name):
            continue
        try:
            request = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            continue
        key = (str(request.get("case_id")), str(request.get("zone")))
        if key not in expected_groups:
            continue
        seen.setdefault(key, []).append({
            "path": rel(path),
            "source_type": request.get("source_type"),
            "source_tilt_y": request.get("source_tilt_y"),
            "trace_token": request.get("trace_token"),
        })
    groups = []
    for key, expected_count in sorted(expected_groups.items()):
        records = sorted(seen.get(key, []), key=lambda value: str(value["trace_token"]))
        strict = len(records) == expected_count and all(
            record["source_type"] == "source_ray" and np.isclose(float(record["source_tilt_y"]), 0.0)
            for record in records
        )
        groups.append({
            "case_id": key[0], "zone": key[1], "expected_chunks": expected_count,
            "actual_chunks": len(records), "strict_source_ray": strict,
        })
    return {
        "chunk_size": CHUNK_SIZE,
        "groups": groups,
        "expected_chunk_count": sum(item["expected_chunks"] for item in groups),
        "actual_chunk_count": sum(item["actual_chunks"] for item in groups),
        "all_strict_source_ray": all(bool(item["strict_source_ray"]) for item in groups),
    }


def weighted_audit(cases: dict[str, dict]) -> dict[str, object]:
    records: list[dict[str, object]] = []
    for case in cases.values():
        if case["case_type"] != "dual_zone":
            continue
        w1 = float(case["w1"])
        for solver, root in (("matlab_rcwa", RAW_MATLAB), ("zemax_user_rcwa", RAW_ZEMAX)):
            frames = {
                zone: pd.read_csv(root / f"{case['case_id']}_{zone}.csv")
                for zone in ("zone1", "zone2")
            }
            weighted = pd.read_csv(root / f"{case['case_id']}_weighted.csv")
            residuals: dict[str, float] = {}
            for column in ("efficiency", "r_total", "t_total", "absorptance"):
                residuals[column] = float(np.max(np.abs(
                    weighted[column].to_numpy(float)
                    - w1 * frames["zone1"][column].to_numpy(float)
                    - (1.0 - w1) * frames["zone2"][column].to_numpy(float)
                )))
            records.append({"solver": solver, "case_id": case["case_id"], "max_residual": max(residuals.values()), "residuals": residuals})
    return {"records": records, "max_residual": max(item["max_residual"] for item in records)}


def passivity_audit() -> dict[str, object]:
    maximum = -float("inf")
    offender = None
    for directory in (RAW_MATLAB, RAW_ZEMAX):
        for path in directory.glob("*.csv"):
            frame = pd.read_csv(path)
            if not {"r_total", "t_total"}.issubset(frame.columns):
                continue
            excess = float(np.max(frame["r_total"].to_numpy(float) + frame["t_total"].to_numpy(float) - 1.0))
            if excess > maximum:
                maximum, offender = excess, rel(path)
    return {"max_r_plus_t_minus_one": maximum, "offender": offender, "passivity_limit": 1e-6, "passes": maximum <= 1e-6}


def direction_audit() -> dict[str, object]:
    maximum = 0.0
    pattern = re.compile(r"max_direction_mapping_residual=([0-9.eE+-]+)")
    count = 0
    for path in RAW_ZEMAX.glob("*.csv"):
        frame = pd.read_csv(path)
        for message in frame.get("message", pd.Series(dtype=str)).astype(str):
            match = pattern.search(message)
            if match:
                count += 1
                maximum = max(maximum, float(match.group(1)))
    return {"message_count": count, "max_mapping_residual": maximum}


def metric_audit() -> tuple[pd.DataFrame, dict[str, object]]:
    path = PROCESSED / "case_metrics.csv"
    metrics = pd.read_csv(path)
    passed = metrics["acceptance_pass"].astype(str).str.lower().eq("true")
    return metrics, {
        "rows": len(metrics),
        "pass_count": int(passed.sum()),
        "fail_count": int((~passed).sum()),
        "all_pass": bool(passed.all()),
    }


def production_spectra_complete(cases: dict[str, dict]) -> bool:
    for case in cases.values():
        expected = expected_wavelengths(case)
        for _, _, zemax_path in zone_rows(case):
            if not zemax_path.exists():
                return False
            frame = pd.read_csv(zemax_path)
            actual = sorted(float(value) for value in frame["wavelength_nm"].unique())
            if not (
                len(actual) == len(expected)
                and np.allclose(actual, expected, atol=1e-6)
                and frame["fourier_max_order"].astype(int).eq(25).all()
                and frame["layer_count"].astype(int).eq(100).all()
                and np.isclose(frame["termination_um"].astype(float), 1.0).all()
            ):
                return False
    return True


def convergence_audit(cases: dict[str, dict]) -> dict[str, object]:
    points = pd.read_csv(PROCESSED / "convergence_points.csv")
    summary = pd.read_csv(PROCESSED / "convergence_summary.csv")
    sweep_path = ROOT / "results" / "raw" / "sweeps" / "convergence" / "sweep_summary.json"
    sweep = json.loads(sweep_path.read_text(encoding="utf-8")) if sweep_path.exists() else {}
    production = points[points["sweep_type"].astype(str).eq("production_check")]
    return {
        "point_rows": len(points),
        "completed_settings": int(sweep.get("completed_settings", 0)),
        "runtime_failures": sweep.get("failures", []),
        "summary_rows": len(summary),
        "converged_summary_rows": int(summary["converged"].astype(str).str.lower().eq("true").sum()),
        "production_check_case_zone_count": int(production[["case_id", "zone"]].drop_duplicates().shape[0]),
        "production_spectra_complete": production_spectra_complete(cases),
    }


def failure_registry(metrics: pd.DataFrame) -> list[dict[str, object]]:
    timestamp = datetime.now(timezone.utc).isoformat()
    rows: list[dict[str, object]] = []
    old_path = LOGS / "failure_registry.csv"
    if old_path.exists():
        with old_path.open("r", encoding="utf-8-sig", newline="") as handle:
            for old in csv.DictReader(handle):
                # compare_solvers and an earlier finalizer may already have
                # appended derived acceptance/convergence rows to this same
                # file.  Only the original runtime-guard events are the
                # historical input; derived rows are rebuilt below so this
                # finalizer remains idempotent.
                if old.get("error_type") not in {"runtime_guard", "not_run_after_runtime_guard"}:
                    continue
                # The original single-center M=25/N=100 production attempt is
                # still unresolved: only the separate M=10/N=25 baseline was
                # completed.  Preserve that distinction even if a previous
                # generator already renamed the historical stage.
                is_unfinished_production = (
                    old.get("case_id") == "single_center"
                    and old.get("error_type") == "runtime_guard"
                    and "25_100" in old.get("evidence_path", "")
                )
                resolved = not is_unfinished_production
                message = old["message"]
                historical_marker = " 后续已由"
                if historical_marker in message:
                    message = message.split(historical_marker, 1)[0]
                if resolved:
                    message += " 后续已由可恢复 M=10/N=25 分块运行完成该基线覆盖；原事件保留作历史证据。"
                rows.append({
                    "timestamp": old.get("timestamp", timestamp), "stage": "historical_runtime_event",
                    "solver": old.get("solver", "zemax_user_rcwa"), "case_id": old.get("case_id", ""),
                    "zone": old.get("zone", ""), "wavelength_nm": old.get("wavelength_nm", ""),
                    "error_type": old.get("error_type", "runtime_guard"), "message": message,
                    "retry_count": old.get("retry_count", 0), "resolved": str(resolved),
                    "evidence_path": old.get("evidence_path", ""),
                })
    cleanup_logs = sorted(LOGS.glob("zemax_runs/*.stderr.txt"))
    for path in cleanup_logs:
        if "CloseApplication" in path.read_text(encoding="utf-8", errors="replace"):
            rows.append({
                "timestamp": timestamp, "stage": "cleanup", "solver": "zemax_user_rcwa",
                "case_id": "dual_weight_low", "zone": "zone2", "wavelength_nm": "",
                "error_type": "cleanup_disconnect", "message": "ZOS-API cleanup IPC disconnect occurred after trace evidence was written; runner was patched to suppress cleanup-only failure.",
                "retry_count": 1, "resolved": "True", "evidence_path": rel(path),
            })
            break
    for _, item in metrics[~metrics["acceptance_pass"].astype(str).str.lower().eq("true")].iterrows():
        rows.append({
            "timestamp": timestamp, "stage": "comparison", "solver": "matlab_rcwa_vs_zemax_user_rcwa",
            "case_id": item["case_id"], "zone": item["zone"], "wavelength_nm": "",
            "error_type": "acceptance_metric", "message": (
                f"RMSE={item['rmse']:.9g}, P95={item['abs_error_p95']:.9g}, "
                f"max_away={item['max_abs_error_away_from_anomaly']:.9g}, peak_shift_nm={item['peak_shift_nm']:.9g}; "
                "one or more pre-registered comparison limits are exceeded."
            ), "retry_count": 0, "resolved": "False", "evidence_path": "results/processed/case_metrics.csv",
        })
    points = pd.read_csv(PROCESSED / "convergence_points.csv")
    for (case_id, zone), group in points[points["sweep_type"].astype(str).eq("production_check")].groupby(["case_id", "zone"]):
        rows.append({
            "timestamp": timestamp, "stage": "convergence", "solver": "matlab_rcwa+zemax_user_rcwa",
            "case_id": case_id, "zone": zone, "wavelength_nm": float(group["target_wavelength_nm"].iloc[0]),
            "error_type": "production_convergence_unverified", "message": "Only the registered M=25/N=100 point check is present; an independent parameter sweep is required before claiming convergence.",
            "retry_count": 0, "resolved": "False", "evidence_path": "results/processed/convergence_summary.csv",
        })
    rows.append({
        "timestamp": timestamp, "stage": "production", "solver": "zemax_user_rcwa", "case_id": "registered_production_spectra",
        "zone": "all", "wavelength_nm": "", "error_type": "production_spectra_incomplete",
        "message": "Registered full M=25/N=100 Zemax spectra were not completed; available spectra are the explicitly labelled M=10/N=25 baseline.",
        "retry_count": 0, "resolved": "False", "evidence_path": "results/raw/zemax",
    })
    return rows


def write_failure_registry(metrics: pd.DataFrame) -> dict[str, int]:
    rows = failure_registry(metrics)
    columns = ["timestamp", "stage", "solver", "case_id", "zone", "wavelength_nm", "error_type", "message", "retry_count", "resolved", "evidence_path"]
    for path in (LOGS / "failure_registry.csv", PROCESSED / "failure_registry.csv"):
        path.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(rows, columns=columns).to_csv(path, index=False)
    unresolved = sum(str(row["resolved"]).lower() != "true" for row in rows)
    return {"rows": len(rows), "unresolved": unresolved}


def make_report(config: dict, cases: dict[str, dict], audit: dict[str, object], metrics: pd.DataFrame, metric_summary: dict[str, object], convergence: dict[str, object], failures: dict[str, int]) -> str:
    now = datetime.now(timezone.utc)
    env = json.loads((LOGS / "environment_check.json").read_text(encoding="utf-8"))
    source = config["zemax"].get("source_type", "rectangle")
    fail_table = []
    for _, item in metrics[~metrics["acceptance_pass"].astype(str).str.lower().eq("true")].iterrows():
        fail_table.append(
            f"| {item['case_id']} | {item['zone']} | {item['rmse']:.9g} | {item['abs_error_p95']:.9g} | {item['max_abs_error_away_from_anomaly']:.9g} | {item['peak_shift_nm']:.3g} |"
        )
    fail_text = "\n".join(fail_table) if fail_table else "| 无 | | | | | |"
    return f"""# Zemax–MATLAB RCWA 独立交叉验证报告

## 结论状态

截至 `{now.isoformat()}`，12 个启用案例均已完成 MATLAB 与 Zemax 的真实 M=10、N=25 基线全谱；双区案例均先分别求解，再生成面积加权结果。共得到 20 个可比较条目，其中 `{metric_summary['pass_count']}/{metric_summary['rows']}` 条达到预注册交叉验证阈值，`{metric_summary['fail_count']}` 条未达到。因此本报告结论为：**基线数据链路和大多数条目通过，但整套预注册生产验收不通过，不能宣称全案例全阈值通过。**

预注册生产档仍为 `M=25, N=100, termination=1.0 µm`。本轮没有把基线结果冒充生产档；完整 M=25/N=100 Zemax 光谱尚未完成，相关限制保留在失败登记表中。

## 环境与物理口径

- ZOS-API 初始化、OpticStudio 应用创建和 Premium license 均成功；环境证据见 [`logs/environment_check.json`](../logs/environment_check.json)。
- 材料表为 400–1700 nm、10 nm 间隔的 Al 快照，求解器按 `n-i*k` 使用；SHA-256 为 `7cc0c92c89bd4b8ccdf38f6b88979aba9151317fd0bb0a1aa3fa47a63e81be0e`。
- TE 极化采用 `RandomPolarization=false, Jx=0, Jy=1, XPhase=YPhase=0`；MATLAB harmonic `+1` 固定对应光学反射级次 `-1`。
- Zemax 使用 PowerShell 5.1、`SplitNSCRays=1`、偏振开启、插值/随机模式关闭。最终基线请求均为 `SourceRay`，`source_tilt_y=0`；载入项目内兼容模板后显式设置源方向余弦与 Jones 向量。
- 级次由 ZRD 子射线实际方向余弦按光栅方程反推，未用效率峰猜级次。Ansys 用户光栅文件以负 File Number 触发重载后恢复正值；格式依据 [Ansys OpticStudio RCWA 文档](https://optics.ansys.com/hc/en-us/articles/42661666095891-Simulating-diffraction-efficiency-of-surface-relief-grating-using-the-RCWA-method)。

## 真实运行覆盖

| 项目 | 证据与结果 |
|---|---|
| 启用案例 | {len(cases)}/12 |
| 基线原始 CSV | {audit['raw']['complete_file_count']}/{audit['raw']['expected_file_count']} 文件完整，含 MATLAB/Zemax、双区和加权文件 |
| 严格 SourceRay 分块请求 | {audit['source']['actual_chunk_count']}/{audit['source']['expected_chunk_count']} 块，全部严格源射线：`{audit['source']['all_strict_source_ray']}` |
| 收敛扫描 | {convergence['point_rows']} 行、{convergence['completed_settings']} 个设置、运行失败 `{len(convergence['runtime_failures'])}` |
| 加权恒等式 | 最大效率/总反射/总透射/吸收率残差 `{audit['weighted']['max_residual']:.3e}` |
| 被动性 | 最大 `R+T-1` `{audit['passivity']['max_r_plus_t_minus_one']:.3e}`，阈值 `1e-6` |
| 方向映射 | 记录的最大方向映射残差 `{audit['direction']['max_mapping_residual']:.3e}` |

分块运行器将每 5 个波长重启一次 ZOS-API 主机，完成块先写入 `results/raw/zemax/sweeps/chunks/`，全部块齐备后才合并到正式根目录；因此正式根目录没有把中断半成品当作完整谱线。

## 交叉验证指标

下表只列出未达阈值的条目；完整表见 [`results/processed/case_metrics.csv`](../results/processed/case_metrics.csv)。

| 案例 | 分区 | RMSE | P95 | 远离异常最大误差 | 峰位偏移 (nm) |
|---|---|---:|---:|---:|---:|
{fail_text}

平面铝 Fresnel 控制、中心单区、低密度、陡闪耀、法向/斜入射以及极端双区的对应条目达到阈值；高密度、浅闪耀和部分双区边界条目仍超出阈值。失败不是被隐藏的运行缺失，而是由完整 MATLAB/Zemax 波长对齐数据实际计算得到。

## 收敛证据与限制

中心案例的真实扫描包含 Fourier 阶数、层数和铝终止厚度；末段变化已达到或接近 `1e-3` 预注册判据，但完整生产档仍只有点检，不能据此宣称所有案例已收敛。收敛原始点见 [`results/processed/convergence_points.csv`](../results/processed/convergence_points.csv)，汇总见 [`results/processed/convergence_summary.csv`](../results/processed/convergence_summary.csv)。

本机许可和 DLL 可用，主要限制是原生 RCWA 在高计算量生产档的运行时间；本轮通过分块重启完成了 M=10/N=25 的全案例覆盖，但没有把有限运行时间当作 M=25/N=100 的成功证据。失败/未验证项见 [`logs/failure_registry.csv`](../logs/failure_registry.csv)，包含历史运行保护事件、实际比较失败、生产收敛未验证和生产全谱未完成。

## 可复现产物

- [`src/grating_profile.py`](../src/grating_profile.py)：三角剖面、Section、材料和级次映射。
- [`src/run_matlab_reference.py`](../src/run_matlab_reference.py)：冻结 MATLAB RCWA 的批处理驱动。
- [`src/zemax_runner.py`](../src/zemax_runner.py)、[`src/zemax_runner.ps1`](../src/zemax_runner.ps1)：ZOS-API、用户文件、ZRD 分段提取。
- [`src/run_zemax_chunked.py`](../src/run_zemax_chunked.py)：可恢复的真实分块运行。
- [`src/run_convergence_sweeps.py`](../src/run_convergence_sweeps.py)：收敛和生产点检。
- [`results/raw/`](../results/raw/)：原始 CSV、ZRD 段记录和请求证据；[`results/processed/`](../results/processed/)：比较、指标、收敛和失败表。
- [`figures/`](../figures/)：PNG/SVG 结果图；[`experiment_manifest.json`](../experiment_manifest.json)：输入、运行模式、审计和文件哈希。

## 运行命令

```powershell
python src/run_matlab_reference.py --order 10 --layers 25 --tag production
python src/run_zemax_chunked.py --case-id dual_center --order 10 --layers 25 --termination 1.0 --chunk-size 5
python src/compare_solvers.py --json
python src/run_convergence_sweeps.py
python src/finalize_experiment.py
python -m pytest -q
python scripts/validate_project.py --final
```
"""


def report_and_manifest(config: dict, cases_list: list[dict]) -> None:
    cases = load_cases(config, cases_list)
    raw = raw_audit(cases)
    source = chunk_request_audit(cases)
    weighted = weighted_audit(cases)
    passivity = passivity_audit()
    direction = direction_audit()
    metrics, metric_summary = metric_audit()
    convergence = convergence_audit(cases)
    failure_summary = write_failure_registry(metrics)
    audit = {"raw": raw, "source": source, "weighted": weighted, "passivity": passivity, "direction": direction}
    report = make_report(config, cases, audit, metrics, metric_summary, convergence, failure_summary)
    (ROOT / "reports" / "final_report.md").write_text(report, encoding="utf-8")

    env = json.loads((LOGS / "environment_check.json").read_text(encoding="utf-8"))
    material = ROOT / config["paths"]["material_csv"]
    case_table = ROOT / config["paths"]["case_table"]
    config_path = ROOT / "configs" / "experiment_config.yaml"
    started = None
    old_manifest = ROOT / "experiment_manifest.json"
    if old_manifest.exists():
        try:
            started = json.loads(old_manifest.read_text(encoding="utf-8")).get("started_utc")
        except json.JSONDecodeError:
            started = None
    now = datetime.now(timezone.utc)
    artifacts: dict[str, str] = {}
    include_roots = [ROOT / "src", ROOT / "matlab", ROOT / "configs", ROOT / "data", ROOT / "scripts", ROOT / "tests", ROOT / "results", ROOT / "figures", ROOT / "reports", ROOT / "logs"]
    for base in include_roots:
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if not path.is_file() or path.suffix.lower() in {".dll", ".exe", ".msi", ".lic", ".zrd"}:
                continue
            artifacts[rel(path)] = sha256(path)
    manifest = {
        "experiment_name": config["project"]["name"],
        "started_utc": started or now.isoformat(),
        "finalized_utc": now.isoformat(),
        "host": {"platform": env.get("powershell_version"), "python": __import__("platform").python_version()},
        "software": {"python": __import__("sys").version, "environment_check": env},
        "inputs": {rel(material): sha256(material), rel(case_table): sha256(case_table), rel(config_path): sha256(config_path)},
        "configuration": config,
        "execution": {
            "mode": "full_registered_case_coverage_baseline_m10_n25_strict_sourceray",
            "baseline": {"fourier_max_order": BASE_ORDER, "layer_count": BASE_LAYERS, "termination_um": BASE_TERMINATION},
            "production": {"fourier_max_order": config["convergence"]["production_fourier_order"], "layer_count": config["convergence"]["production_layer_count"], "termination_um": config["convergence"]["production_termination_um"], "full_spectra_complete": convergence["production_spectra_complete"]},
            "commands": ["python src/run_matlab_reference.py --order 10 --layers 25 --tag production", "python src/run_zemax_chunked.py --case-id <case_id> --order 10 --layers 25 --termination 1.0 --chunk-size 5", "python src/compare_solvers.py --json", "python src/run_convergence_sweeps.py", "python src/finalize_experiment.py"],
            "resume": True,
        },
        "case_count": len(cases_list), "enabled_case_count": len(cases),
        "audit": {"raw": raw, "source_requests": source, "weighted": weighted, "passivity": passivity, "direction_mapping": direction, "metrics": metric_summary, "convergence": convergence, "failure_registry": failure_summary},
        "failure_count": failure_summary["rows"], "unresolved_failure_count": failure_summary["unresolved"],
        "artifacts": artifacts,
        "conclusion_status": "partial_acceptance_with_documented_limits",
    }
    (ROOT / "experiment_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    config, cases = zr._load_config()
    report_and_manifest(config, cases)
    print(json.dumps({"status": "finalized", "manifest": str(ROOT / "experiment_manifest.json")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
