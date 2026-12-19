"""
Compare codecarbon's GPU energy with an independent nvidia-smi power log.

On a GPU host codecarbon reads the GPU through NVML, a hardware counter, while
its CPU share may still be a load x TDP estimate. This isolates the GPU share:
for every codecarbon row with a run window and a ``codecarbon_gpu_kwh`` figure,
it integrates the nvidia-smi samples over that window and reports both.

The log is what ``run_with_gpu_reference.sh`` writes:

    nvidia-smi --query-gpu=timestamp,index,power.draw --format=csv,noheader,nounits -lms 200

Each line is ``YYYY/MM/DD HH:MM:SS.fff, index, watts`` in host local time, the
same clock the harness stamps run windows with; the older two-column log
(no index, one GPU) is read as GPU 0. On a multi-GPU host nvidia-smi writes one
line per GPU, so each GPU is integrated on its own and the results summed:
codecarbon's NVML share covers every visible GPU. Both sides are whole-board
GPU power, so no idle baseline is subtracted. Stdlib only.

Usage:
    python3 gpu_reference.py --log ~/fairmind-gpu-power.csv \\
        --runs results/measurement/gpu_runs_ref.csv --out results/measurement/gpu_reference.csv
"""

from __future__ import annotations

import argparse
import csv
import statistics
from datetime import datetime
from pathlib import Path


def parse_log_by_gpu(lines: list[str]) -> dict[str, list[tuple[float, float]]]:
    """Return {gpu index: [(epoch seconds, watts)]}, skipping unparsable lines."""
    by_gpu: dict[str, list[tuple[float, float]]] = {}
    for line in lines:
        parts = [p.strip() for p in line.split(",")]
        if len(parts) not in (2, 3):
            continue
        index, watts = ("0", parts[1]) if len(parts) == 2 else (parts[1], parts[2])
        try:
            when = datetime.strptime(parts[0], "%Y/%m/%d %H:%M:%S.%f").timestamp()
            by_gpu.setdefault(index, []).append((when, float(watts)))
        except ValueError:
            continue
    return by_gpu


def parse_log(lines: list[str]) -> list[tuple[float, float]]:
    """Single-GPU log: GPU 0's (epoch seconds, watts) samples."""
    return parse_log_by_gpu(lines).get("0", [])


def integrate_kwh(samples: list[tuple[float, float]], start: float, end: float) -> tuple[float, int]:
    """Trapezoid-integrate watts over [start, end]; returns (kWh, samples used)."""
    inside = [(t, w) for t, w in samples if start <= t <= end]
    if len(inside) < 2:
        return 0.0, len(inside)
    joules = sum((t2 - t1) * (w1 + w2) / 2.0 for (t1, w1), (t2, w2) in zip(inside, inside[1:]))
    return joules / 3_600_000.0, len(inside)


def compare(by_gpu: dict[str, list[tuple[float, float]]], runs: list[dict[str, str]]) -> list[dict[str, str]]:
    out = []
    for row in runs:
        if row.get("measurement_method") != "codecarbon" or not row.get("codecarbon_gpu_kwh"):
            continue
        if not row.get("started_at") or not row.get("ended_at"):
            continue
        per_gpu = {i: integrate_kwh(s, float(row["started_at"]), float(row["ended_at"])) for i, s in by_gpu.items()}
        ref = sum(kwh for kwh, _ in per_gpu.values())
        n = min((count for _, count in per_gpu.values()), default=0)  # fewest samples on any GPU
        tracked = float(row["codecarbon_gpu_kwh"])
        out.append(
            {
                "workload_id": row["workload_id"],
                "run_id": row["run_id"],
                "duration_seconds": row["duration_seconds"],
                "n_gpus": str(len(per_gpu)),
                "n_power_samples": str(n),
                "reference_gpu_kwh": f"{ref:.6g}",
                "reference_gpu0_kwh": f"{per_gpu.get('0', (0.0, 0))[0]:.6g}",
                "codecarbon_gpu_kwh": f"{tracked:.6g}",
                "pct_error": f"{(tracked - ref) / ref * 100.0:.2f}" if ref > 0 else "",
            }
        )
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="codecarbon GPU energy vs nvidia-smi")
    parser.add_argument("--log", required=True, type=Path)
    parser.add_argument("--runs", required=True, type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)

    by_gpu = parse_log_by_gpu(args.log.read_text(encoding="utf-8").splitlines())
    with args.runs.open(encoding="utf-8") as handle:
        rows = compare(by_gpu, list(csv.DictReader(handle)))
    if args.out and rows:
        with args.out.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    errors = [abs(float(r["pct_error"])) for r in rows if r["pct_error"]]
    print(f"parsed {sum(map(len, by_gpu.values()))} power samples on {len(by_gpu)} GPU(s); compared {len(rows)} runs")
    if errors:
        print(f"codecarbon GPU energy vs nvidia-smi: median abs error {statistics.median(errors):.1f}%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
