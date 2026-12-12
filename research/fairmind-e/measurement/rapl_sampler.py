"""Log every RAPL domain's cumulative energy counter every 200 ms.

Output CSV: unix_time, then one column per domain (microjoules, raw counter;
wraparound is handled at analysis time using max_energy_range_uj).
Same sensor the tracker reads, so this checks integration, not accuracy.
"""
import pathlib
import sys
import time

root = pathlib.Path("/sys/class/powercap")
doms = sorted(p for p in root.glob("intel-rapl:*") if (p / "energy_uj").exists())
names = [f"{p.name}:{(p / 'name').read_text().strip()}" for p in doms]
out = open(sys.argv[1], "w", buffering=1)
out.write("# max_energy_range_uj " + " ".join(
    f"{n}={(p / 'max_energy_range_uj').read_text().strip()}" for n, p in zip(names, doms)) + "\n")
out.write("unix_time," + ",".join(names) + "\n")
while True:
    t = time.time()
    out.write(f"{t:.3f}," + ",".join((p / "energy_uj").read_text().strip() for p in doms) + "\n")
    time.sleep(max(0.0, 0.2 - (time.time() - t)))
