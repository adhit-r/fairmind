# Bare-metal RAPL run, 2026-12-12: AWS m5zn.metal

First host where codecarbon reads a hardware counter for the CPU and the
harness does not downgrade the row. Answers the open item from the T4 run
(`RESULTS_T4_2026-12-06.md`): a host that reaches `tool_estimated` end to end.

Artifacts: `m5zn_runs_ref.csv` (60 rows: 4 workloads x 5 iterations x 3
methods), `m5zn_runs_ref_mitigations.csv` (55 pair rows, five repeats),
`m5zn_rapl.csv` (every RAPL domain's raw counter every 200 ms, 26,878
samples), `m5zn_rapl_reference.csv`, `m5zn_timing_pass.csv`; workload size in
`../../measurement/overrides_m5zn.json`; sampler `../../measurement/rapl_sampler.py`;
comparison `../../measurement/rapl_reference.py`.

## Host and protocol

- AWS EC2 `m5zn.metal`, us-east-1a, bare metal. 2 x Intel Xeon Platinum 8252C
  (Cascade Lake, 3.8 GHz), 48 vCPU, 188 GB RAM, no GPU. Ubuntu 24.04, kernel
  7.0.0-1021-aws. On demand at about $3.96/h; up 13:21 to 15:10 UTC.
- RAPL domains readable: package-0, package-1, and a DRAM domain per socket.
  `energy_uj` was made world-readable so the harness ran as a normal user.
- Python 3.12, torch 2.15.0+cpu, codecarbon 3.3.3 (same versions as the T4).
  codecarbon reported its CPU sensor in `intel_rapl` mode, not `cpu_load`.
- Code: main at af10cab (includes #605, the Ember 2025 grid table).
- Timing pass with `overrides_m4.json`: W1 570 s, W2 73 s, W3 79 s, W4 90 s.
  W1 and W4 scaled to about 80 s.
- Run: `harness.py --workload all --iterations 5 --region IND --seed 1337
  --gap-seconds 20 --mitigations --mitigation-iterations 5`, with
  `rapl_sampler.py` logging alongside. 13:38 to 15:08 UTC. No warm-up
  iteration was discarded.

## Provenance class and gate decision

| Method | Rows | Class | Confidence | Risk tier | Decision |
|---|---|---|---|---|---|
| codecarbon | 20 | `tool_estimated` | 0.75 | low | **go** |
| manual FLOP | 20 | `manual` | 0.20 | medium | conditional go |
| cloud billing | 20 | unknown (no invoice) | - | - | - |

Risk tier is the harness's `risk_tier` field. The impact level is low for both
methods; the FLOP rows' medium risk tier comes from their low confidence.

All 20 codecarbon rows are `tool_estimated`. This is the first host in the
study where the gate's decision differs by provenance for the same physical
runs: the tracker rows go, the FLOP rows of the same runs get conditional go.

## codecarbon against the RAPL log

Medians of five per workload. "cc - package" is codecarbon's total minus the
RAPL package energy, divided by run time.

| Workload | Seconds | codecarbon kWh | RAPL package kWh | RAPL DRAM kWh | cc - package | DRAM counter | Package |
|---|---|---|---|---|---|---|---|
| W1 classical ML | 78.8 | 0.010623 | 0.009425 | 0.000464 | 54.7 W | 21.2 W | 431 W |
| W2 fine-tune | 70.2 | 0.006056 | 0.004992 | 0.000541 | 54.6 W | 27.7 W | 256 W |
| W3 RAG | 78.6 | 0.006579 | 0.005386 | 0.000618 | 54.6 W | 28.3 W | 247 W |
| W4 embeddings | 86.2 | 0.009819 | 0.008515 | 0.000574 | 54.5 W | 24.0 W | 356 W |

- codecarbon minus package stays within 54.0 to 55.6 W on every run (medians
  54.3 to 54.7 W per workload) while package power ranges from 247 to 431 W. So codecarbon's CPU share matches the
  RAPL package counter, and the rest is its RAM figure: a constant derived from
  installed memory, not a reading.
- The DRAM counter reads 21 to 28 W, so codecarbon's RAM share is about 2 to
  2.6 times the counter. Against package plus DRAM, codecarbon's total is 7 to
  10% high (median 8.7%).
- **What this does and does not show.** Both sides read the same RAPL package
  counter, so the match checks integration, not accuracy; RAPL is a modelled
  counter on Intel parts. The DRAM comparison is between codecarbon's estimate
  and RAPL's DRAM domain, which codecarbon does not read.
- **For the gate.** The harness downgrades a row only when the CPU share is
  estimated (`_codecarbon_cpu_load_fallback`). The RAM share is always
  estimated and never checked, so a `tool_estimated` row on this host still
  carries an estimated component worth 11 to 18% of its total. "Classed by its
  weakest part" holds for the CPU, not for memory.

## FLOP estimate

The analytic FLOP figure is 0.00 to 0.52 times codecarbon (W1 rounds to 0.00,
W2 0.52, W3 0.06, W4 0.11). On this host the FLOP model is low by a factor of
2 to hundreds, the opposite direction from the T4, where it was 3 to 4.4 times
high.

## Mitigations (five repeats, codecarbon energy)

| Mitigation | m5zn, median (range) | Time | M4 | T4 |
|---|---|---|---|---|
| bfloat16 fine-tune (W2) | +44.7% (+42.4..+47.1) | 1.38x | +4071% | +8.3% |
| float32 RAG (W3) | -28.5% (-28.9..-27.2) | 0.71x | -15.9% | - |
| batching, embeddings (W4) | +25.3% (+22.9..+32.1) | 0.78x | -1.3% | - |
| region shift (recomputation) | -94.66% | - | - | -94.25% |
| time shift (recomputation) | -33.90% | - | - | -33.90% |

- bfloat16 costs energy on all three hosts, by very different amounts:
  Cascade Lake has AVX-512 but no native bfloat16 instructions.
- Batching finishes 22% faster but uses 25% more energy: package power rises
  more than run time falls. On the M4 it was neutral. A time-based saving
  claim would credit it; an energy measurement does not.
- float32 RAG saves energy on both CPU hosts.
- Region and time shifts recompute one run against the grid table; they are
  not measurements. The region-shift figure changed from -94.25% to -94.66%
  because #605 replaced the table.
- Every mitigation pair row is `manual`: pair carbon flows through the bundled
  intensity table (weakest-link rule).

## Readings for the paper

1. On bare metal the tracker's CPU share is read from RAPL and the gate
   classes the run `tool_estimated`; with the T4 (GPU share from NVML), both
   processor kinds are now covered by a counter on some host, though not on
   one machine together.
2. The gate now separates provenance on real runs: go for the tracker,
   conditional go for the FLOP estimate of the same work.
3. The RAM share is the remaining estimate inside a `tool_estimated` row
   (11 to 18% of it here), and the harness does not check it.
4. `measured` is still not reached: no harness method produces it.
5. Mitigation outcomes depend on the host: batching saves time and costs
   energy here, and bfloat16's penalty ranges from 8% to 41 times.
