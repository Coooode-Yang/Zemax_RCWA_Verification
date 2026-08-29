"""Run the Zemax reference in restartable wavelength chunks.

OpticStudio 2024 R1 can accumulate native ray-trace overhead when a single
ZOS-API process traces a very long wavelength list.  This runner keeps the
same request, DLL, ray settings, and raw segment evidence as ``zemax_runner``
but restarts the API host after each small chunk.  A completed chunk is never
replaced unless ``--no-resume`` is requested, so an interrupted scan can be
continued without relabelling partial output as a production spectrum.
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import sys

import pandas as pd

import zemax_runner as zr


CHUNK_ROOT = zr.RAW_DIR / "sweeps" / "chunks"


def _enabled(case: dict) -> bool:
    return case["enabled"].strip().lower() in {"1", "true", "yes"}


def _case_zones(case: dict) -> list[tuple[str, float]]:
    return zr._case_zones(case)


def _chunk_path(case_id: str, zone: str, index: int, tag: str) -> Path:
    root = CHUNK_ROOT if tag == "production" else CHUNK_ROOT / tag
    return root / case_id / zone / f"chunk_{index:04d}.csv"


def _valid_chunk(path: Path) -> bool:
    if not path.exists() or path.stat().st_size == 0:
        return False
    try:
        frame = pd.read_csv(path)
    except (OSError, pd.errors.ParserError):
        return False
    return set(zr.RAW_COLUMNS).issubset(frame.columns) and len(frame) > 0


def _run_zone(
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
    chunk_size: int,
    resume: bool,
    force_from_chunk: int | None = None,
    output_tag: str = "production",
) -> pd.DataFrame:
    root = CHUNK_ROOT if output_tag == "production" else CHUNK_ROOT / output_tag
    zone_dir = root / case["case_id"] / zone
    zone_dir.mkdir(parents=True, exist_ok=True)
    chunks: list[pd.DataFrame] = []
    for index, start in enumerate(range(0, len(wavelengths), chunk_size)):
        current = wavelengths[start : start + chunk_size]
        output = _chunk_path(case["case_id"], zone, index, output_tag)
        can_resume = resume and (force_from_chunk is None or index < force_from_chunk)
        if can_resume and _valid_chunk(output):
            chunks.append(pd.read_csv(output)[zr.RAW_COLUMNS])
            print(json.dumps({"case_id": case["case_id"], "zone": zone, "chunk": index, "status": "resumed", "points": len(current)}, ensure_ascii=False), flush=True)
            continue
        tag = f"chunk{index:04d}" if output_tag == "production" else f"{output_tag}_chunk{index:04d}"
        request, segment_csv, metadata_json = zr._write_request(
            case, zone, theta, current, config, order, layers, termination,
            file_number, user_file, tag,
        )
        print(json.dumps({"case_id": case["case_id"], "zone": zone, "chunk": index, "status": "running", "wavelengths": current}, ensure_ascii=False), flush=True)
        zr._run_api(request, request.stem)
        if not segment_csv.exists():
            raise RuntimeError(f"Zemax chunk completed without segment evidence: {segment_csv}")
        segments = pd.read_csv(segment_csv)
        frame = zr._convert_segments(
            case, zone, theta, current, segments, order, layers, termination,
            file_number, metadata_json,
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        frame.to_csv(output, index=False)
        chunks.append(frame[zr.RAW_COLUMNS])
        print(json.dumps({"case_id": case["case_id"], "zone": zone, "chunk": index, "status": "completed", "points": len(current), "rows": len(frame)}, ensure_ascii=False), flush=True)
    if not chunks:
        raise RuntimeError(f"No completed Zemax chunks for {case['case_id']}/{zone}")
    return pd.concat(chunks, ignore_index=True).sort_values(["wavelength_nm", "diffraction_order"]).reset_index(drop=True)


def run_case(
    case: dict,
    config: dict,
    order: int,
    layers: int,
    termination: float,
    chunk_size: int,
    resume: bool,
    only_zone: str | None = None,
    force_from_chunk: int | None = None,
    output_tag: str = "production",
) -> list[Path]:
    file_number, user_file = zr.reserve_user_grating_file(config)
    wavelengths = zr._matlab_wavelengths(case, output_tag)
    if wavelengths is None:
        wavelengths = zr.wavelength_grid(float(case["wavelength_start_nm"]), float(case["wavelength_stop_nm"]), float(case["wavelength_step_nm"]))
    zone_frames: dict[str, pd.DataFrame] = {}
    outputs: list[Path] = []
    requested_zones = _case_zones(case)
    if only_zone is not None:
        requested_zones = [(zone, theta) for zone, theta in requested_zones if zone == only_zone]
        if not requested_zones:
            raise ValueError(f"Zone {only_zone!r} is not defined for {case['case_id']}")
    for zone, theta in requested_zones:
        frame = _run_zone(case, zone, theta, wavelengths, config, order, layers, termination, file_number, user_file, chunk_size, resume, force_from_chunk, output_tag)
        output = zr._raw_path(case["case_id"], zone, output_tag)
        output.parent.mkdir(parents=True, exist_ok=True)
        frame.to_csv(output, index=False)
        zone_frames[zone] = frame
        outputs.append(output)
    if case["case_type"] == "dual_zone" and {"zone1", "zone2"}.issubset(zone_frames):
        weighted = zr._weighted_rows(case, zone_frames["zone1"], zone_frames["zone2"])
        output = zr._raw_path(case["case_id"], "weighted", output_tag)
        weighted.to_csv(output, index=False)
        outputs.append(output)
    return outputs


def _load() -> tuple[dict, list[dict]]:
    return zr._load_config()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-id", default=None)
    parser.add_argument("--order", type=int, default=10)
    parser.add_argument("--layers", type=int, default=25)
    parser.add_argument("--termination", type=float, default=1.0)
    parser.add_argument("--chunk-size", type=int, default=5)
    parser.add_argument("--no-resume", action="store_true")
    parser.add_argument("--zone", choices=["zone1", "zone2"], default=None)
    parser.add_argument("--tag", default="production",
                        help="raw-output tag; non-production tags are isolated under results/raw/*/sweeps")
    parser.add_argument("--force-from-chunk", type=int, default=None,
                        help="rerun chunks at or after this index while resuming earlier valid chunks")
    args = parser.parse_args()
    if args.chunk_size < 1:
        raise SystemExit("--chunk-size must be positive")
    config, cases = _load()
    selected = [case for case in cases if _enabled(case) and (args.case_id is None or case["case_id"] == args.case_id)]
    if not selected:
        raise SystemExit(f"No enabled case matched {args.case_id!r}")
    for case in selected:
        outputs = run_case(case, config, args.order, args.layers, args.termination, args.chunk_size,
                           not args.no_resume, args.zone, args.force_from_chunk, args.tag)
        print(json.dumps({"case_id": case["case_id"], "outputs": [str(path) for path in outputs]}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
