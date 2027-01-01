# Bare-metal AMD RAPL run, 2026-12-18: AWS m8azn.metal-12xl

Second bare-metal host, after the Xeon m5zn.metal (`RESULTS_M5ZN_2026-12-12.md`).
What it adds: AMD RAPL, which exposes a package counter but no DRAM domain, and
a CPU with native bfloat16 (AVX-512 BF16).

Artifacts: `m8azn_runs_ref.csv` (60 rows: 4 workloads x 5 iterations x 3
methods), `m8azn_runs_ref_mitigations.csv` (55 pair rows, five repeats),
`m8azn_rapl.csv` (every RAPL domain's raw counter every 200 ms, 28,149
samples), `m8azn_rapl_reference.csv`, `m8azn_timing_pass.csv`; workload size in
`../../measurement/overrides_m8azn.json`; sampler `../../measurement/rapl_sampler.py`;
comparison `../../measurement/rapl_reference.py`.

## Host and protocol

- AWS EC2 `m8azn.metal-12xl`, us-east-1d, bare metal. One socket, 48 cores,
  SMT off, 188 GB RAM, no GPU. `lscpu` names the part "AMD EPYC 9R05 64-Core
  Processor"; the AWS price list names it EPYC 9575F. Ubuntu 24.04, kernel
  7.0.0-1021-aws, governor `performance`, boost on. On demand at $4.955/h;
  up 17:57 to about 20:05 UTC, about $10.50.
- RAPL domains readable through powercap (`intel_rapl_msr`): `package-0` and
  `core`. No DRAM domain. `energy_uj` was made world-readable so the harness
  ran as a normal user.
- Python 3.12.3, torch 2.15.0+cpu, codecarbon 3.3.3 (same as H3 and H4).
  Every codecarbon row is `tool_estimated`, so codecarbon read RAPL and did not
  fall back to `cpu_load`.
- Code: main at c04f3024.
- Timing pass with `overrides_m5zn.json`: W1 52.5 s, W2 41.7 s, W3 19.0 s,
  W4 32.7 s. All four scaled to about 80 s.
- Run: `harness.py --workload all --iterations 5 --region IND --seed 1337
  --gap-seconds 20 --mitigations --mitigation-iterations 5
  --config-overrides overrides_m8azn.json`, with `rapl_sampler.py` logging
  from a five-minute idle baseline (18:16:37 to 18:21:37 UTC) through the end.
  Main runs 18:21:59 to 18:55:02 UTC, mitigations to 19:50 UTC. Quiet host:
  top process at 0.1% CPU before the run. No warm-up iteration was discarded.
- Idle package power over the baseline: 73.5 W.

## Provenance class and gate decision

| Method | Rows | Class | Confidence | Risk tier | Decision |
|---|---|---|---|---|---|
| codecarbon | 20 | `tool_estimated` | 0.75 | low | **go** |
| manual FLOP | 20 | `manual` | 0.20 | medium | conditional go |
| cloud billing | 20 | unknown (no invoice) | - | - | - |

Risk tier is the harness's `risk_tier` field. The impact level is low for both
methods; the FLOP rows' medium risk tier comes from their low confidence.

Same split as on the m5zn: the tracker rows go, the FLOP rows of the same runs
get conditional go.

## codecarbon against the RAPL log

Medians of five per workload. "cc - package" is codecarbon's total minus the
RAPL package energy, divided by run time.

| Workload | Seconds | codecarbon kWh | RAPL package kWh | cc - package | Package | cc vs package |
|---|---|---|---|---|---|---|
| W1 classical ML | 80.0 | 0.006735 | 0.005517 | 54.6 W | 253 W | +21.5% |
| W2 fine-tune | 80.6 | 0.008435 | 0.007207 | 54.8 W | 321 W | +17.1% |
| W3 RAG | 79.6 | 0.007910 | 0.006710 | 54.4 W | 303 W | +17.9% |
| W4 embeddings | 80.6 | 0.008663 | 0.007449 | 54.6 W | 333 W | +16.5% |

- codecarbon minus package is 54.4 to 54.8 W on every workload while package
  power ranges from 253 to 333 W: the same fixed RAM figure as on the m5zn
  (54.3 to 54.7 W there), derived from installed memory (188 GB on both).
- There is no DRAM counter on this host, so that RAM figure, 14 to 18% of each
  `tool_estimated` row, has nothing to be checked against. On the m5zn it was
  about 2 to 2.6 times the DRAM counter.
- **What this does and does not show.** Both sides read the same RAPL package
  counter, so the match checks integration, not accuracy. AMD RAPL is also a
  modelled counter.

## FLOP estimate

The analytic FLOP figure is 0.007 to 0.72 times codecarbon (W1 0.007, W2 0.72,
W3 0.21, W4 0.31): low on every workload, as on the m5zn.

## Mitigations (five repeats, codecarbon energy)

| Mitigation | m8azn, median (range) | Time | m5zn |
|---|---|---|---|
| bfloat16 fine-tune (W2) | +1.6% (-0.2..+2.3) | 1.21x | +44.7% |
| float32 RAG (W3) | -18.1% (-18.3..-17.7) | 0.85x | -28.5% |
| batching, embeddings (W4) | -30.8% (-33.0..-30.5) | 0.55x | +25.3% |
| region shift (recomputation) | -94.66% | - | -94.66% |
| time shift (recomputation) | -33.90% | - | -33.90% |

- With native bfloat16 the cast is close to energy-neutral (+1.6%), against
  +45% on Cascade Lake, which lacks it. It is still 21% slower here.
- Batching saves 31% and finishes in 0.55 of the time; on the m5zn it saved
  time and cost 25% more energy. The direction of the same mitigation depends
  on the host.
- float32 RAG saves energy on every CPU host so far.
- Region and time shifts recompute one run against the grid table; they are
  not measurements.
- Every mitigation pair row is `manual`: pair carbon flows through the bundled
  intensity table (weakest-link rule).

## Readings

1. AMD RAPL works end to end: codecarbon reads it, and the gate classes the
   rows `tool_estimated` and returns go.
2. The RAM share is still a fixed figure inside a `tool_estimated` row, and on
   AMD no counter exists to check it. The harness does not check it either.
3. Mitigation outcomes depend on the host: bfloat16 costs +45% without native
   support and +1.6% with it; batching costs 25% on one host and saves 31% on
   the other.
4. `measured` is still not reached: no harness method produces it.

## Teardown

Instance terminated; root volume (DeleteOnTermination), security group and key
pair deleted; no Elastic IP. Checked with describe calls after termination.
