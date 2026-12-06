"""Hand-checked cases for gpu_reference.py."""

from __future__ import annotations

import importlib.util
import unittest
from datetime import datetime
from pathlib import Path

_PATH = Path(__file__).resolve().parents[1] / "measurement" / "gpu_reference.py"
_spec = importlib.util.spec_from_file_location("gpu_reference", _PATH)
gpu_reference = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gpu_reference)


class GpuReferenceTest(unittest.TestCase):
    def test_constant_power_integrates_to_watts_times_time(self) -> None:
        base = datetime(2026, 12, 6, 10, 0, 0)
        lines = [f"{base.strftime('%Y/%m/%d %H:%M:%S')}.{ms:03d}, 72.00" for ms in (0,)]
        lines += [f"2026/12/06 10:00:{s:02d}.000, 72.00" for s in range(1, 11)]
        lines.append("garbage line")
        samples = gpu_reference.parse_log(lines)
        self.assertEqual(len(samples), 11)
        start = base.timestamp()
        kwh, n = gpu_reference.integrate_kwh(samples, start, start + 10)
        self.assertEqual(n, 11)
        self.assertAlmostEqual(kwh, 72 * 10 / 3_600_000, places=12)

    def test_compare_reports_percent_error_for_gpu_rows_only(self) -> None:
        start = datetime(2026, 12, 6, 10, 0, 0).timestamp()
        samples = [(start + s, 100.0) for s in range(0, 11)]
        ref = 100 * 10 / 3_600_000
        runs = [
            {"measurement_method": "codecarbon", "codecarbon_gpu_kwh": f"{ref * 1.1}",
             "started_at": f"{start}", "ended_at": f"{start + 10}", "workload_id": "w",
             "run_id": "r1", "duration_seconds": "10"},
            {"measurement_method": "manual_flop", "codecarbon_gpu_kwh": "",
             "started_at": f"{start}", "ended_at": f"{start + 10}", "workload_id": "w",
             "run_id": "r1", "duration_seconds": "10"},
        ]
        rows = gpu_reference.compare(samples, runs)
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(float(rows[0]["pct_error"]), 10.0, places=1)


if __name__ == "__main__":
    unittest.main(verbosity=1)
