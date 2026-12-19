"""
Compare codecarbon's energy with a RAPL counter log over the same run windows.

On a bare-metal Linux host codecarbon reads the CPU package through RAPL
(``intel_rapl`` mode) and estimates RAM from installed memory. This integrates
the RAPL log that ``rapl_sampler.py`` writes over each codecarbon row's run
window and reports package and DRAM energy next to codecarbon's total.

Both sides read the same RAPL counters for the CPU, so agreement on the package
share checks integration, not accuracy. The DRAM column is RAPL's own DRAM
domain, which codecarbon does not read; it shows how far the RAM estimate is
from the counter. AMD hosts expose no DRAM domain: the DRAM cell is left empty
and codecarbon is compared with the package alone. Counter wraparound is handled with ``max_energy_range_uj``.
Stdlib only.

Usage:
    python3 rapl_reference.py --log m5zn_rapl.csv \\
        --runs results/measurement/m5zn_runs_ref.csv --out results/measurement/m5zn_rapl_reference.csv
"""

from __future__ import annotations

import argparse
import bisect
import csv
import statistics
from pathlib import Path


def read_log(path: Path) -> tuple[list[str], dict[str, int], list[float], list[list[int]]]:
    lines = path.read_text().splitlines()
    ranges = dict(kv.split("=") for kv in lines[0].removeprefix("# max_energy_range_uj ").split())
    names = lines[1].split(",")[1:]
    times: list[float] = []
    rows: list[list[int]] = []
    for line in lines[2:]:
        parts = line.split(",")
        if len(parts) != len(names) + 1:
            continue  # a line cut short when the sampler was killed
        times.append(float(parts[0]))
        rows.append([int(p) for p in parts[1:]])
    return names, {k: int(v) for k, v in ranges.items()}, times, rows


def counter_delta(values: list[int], wrap: int) -> int:
    """Sum of successive increments, adding the range back on wraparound."""
    total = 0
    for a, b in zip(values, values[1:]):
        total += b - a if b >= a else b + wrap - a
    return total


def window_kwh(names, ranges, times, rows, start: float, end: float, kind: str) -> float:
    i, j = bisect.bisect_left(times, start), bisect.bisect_right(times, end)
    if j - i < 2:
        return float("nan")
    uj = 0
    for k, name in enumerate(names):
        if name.endswith(":" + kind) or (kind == "package" and ":package-" in name):
            uj += counter_delta([r[k] for r in rows[i:j]], ranges[name])
    return uj / 3.6e12


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", type=Path, required=True)
    ap.add_argument("--runs", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    names, ranges, times, rows = read_log(args.log)
    has_dram = any(n.endswith(":dram") for n in names)
    out = []
    for r in csv.DictReader(args.runs.open()):
        if r["measurement_method"] != "codecarbon" or r["method_available"] != "true" or not r["started_at"]:
            continue
        s, e = float(r["started_at"]), float(r["ended_at"])
        pkg = window_kwh(names, ranges, times, rows, s, e, "package")
        dram = window_kwh(names, ranges, times, rows, s, e, "dram") if has_dram else 0.0
        cc = float(r["energy_kwh"])
        out.append({
            "workload_id": r["workload_id"], "run_id": r["run_id"],
            "seconds": f"{e - s:.1f}", "codecarbon_kwh": f"{cc:.6f}",
            "rapl_package_kwh": f"{pkg:.6f}", "rapl_dram_kwh": f"{dram:.6f}" if has_dram else "",
            # on a host without a DRAM domain this is codecarbon against the package alone
            "codecarbon_vs_package_plus_dram_pct": f"{(cc / (pkg + dram) - 1) * 100:.2f}",
            "provenance_class": r["provenance_class"],
        })
    with args.out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0]))
        w.writeheader()
        w.writerows(out)
    for row in out:
        print(row["workload_id"], row["run_id"], row["seconds"], row["codecarbon_kwh"],
              row["rapl_package_kwh"], row["rapl_dram_kwh"], row["codecarbon_vs_package_plus_dram_pct"])
    errs = [abs(float(x["codecarbon_vs_package_plus_dram_pct"])) for x in out]
    ref = "package + DRAM" if has_dram else "package; no DRAM domain"
    print(f"{len(out)} runs; median |codecarbon - ({ref})| = {statistics.median(errs):.2f}%")


assert counter_delta([10, 20, 5], wrap=30) == 25  # 10 up, then wrap: 30 - 20 + 5

if __name__ == "__main__":
    main()
