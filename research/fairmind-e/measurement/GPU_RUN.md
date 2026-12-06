# GPU calibration run (Lightning AI)

Tests the upper provenance classes, which no Apple host can reach. On a GPU,
codecarbon reads the GPU's own power counter (NVML) instead of estimating from
CPU load. This run compares that GPU figure with an independent `nvidia-smi`
power log, sampled every 200 ms, over the same run windows.

What it does not settle: cloud machines usually hide the CPU's energy counters
(RAPL), so codecarbon's CPU share stays a load x TDP estimate and the harness
still classes the whole row `manual`. The GPU share is the measured part, and
`gpu_reference.py` compares exactly that. A bare-metal Linux host is still
needed to test the CPU side.

## Pick the GPU

Prefer an **L4** (Ada, native bfloat16). A **T4** (Turing) is cheaper but has
no native bfloat16, so the bfloat16 mitigation may again run slowly, which
would repeat the Mac result rather than test the "native hardware" case.
On Lightning's free tier every GPU except the T4 needs a verified card on file.
The first run (T4, 2026-12-06) took 18 minutes; see
`../results/measurement/RESULTS_T4_2026-12-06.md`. Budgeted at
2 to 3 hours, about $1.50 to $2.50 at Lightning's rates, often
within the free credits.

## Steps

1. Start a Studio with an L4 (or T4) in the Lightning web app. In a Studio
   terminal:

   ```bash
   git clone https://github.com/adhit-r/fairmind.git && cd fairmind/apps/backend
   pip install uv && uv sync --extra dev --extra test --extra research && uv pip install torch
   export UV_NO_SYNC=1   # a plain `uv run` re-syncs and uninstalls torch
   uv run python -c "import torch, codecarbon; print(torch.cuda.is_available(), torch.cuda.get_device_name(0))"
   ```

   The last line must print `True` and the GPU name.

2. Check that codecarbon sees the GPU (look for a GPU line, not only CPU/RAM):

   ```bash
   uv run python -c "from codecarbon import OfflineEmissionsTracker as T; t=T(country_iso_code='IND', log_level='error'); t.start(); t.stop(); print([type(h).__name__ for h in t._hardware])"
   ```

3. Timing pass: one fine-tune iteration on the GPU.

   ```bash
   uv run python ../../research/fairmind-e/measurement/harness.py --workload w2 --iterations 1 \
       --region IND --seed 1337 --methods codecarbon \
       --config-overrides ../../research/fairmind-e/measurement/overrides_gpu.json \
       --output /tmp/gpu_timing.csv
   ```

   Read `duration_seconds` from `/tmp/gpu_timing.csv` and scale `steps` in
   `overrides_gpu.json` so one iteration takes about 80 s.

4. The run (keep the Studio otherwise idle):

   ```bash
   cd ~/fairmind && bash research/fairmind-e/measurement/run_with_gpu_reference.sh
   ```

5. Bring back `research/fairmind-e/results/measurement/gpu_runs_ref.csv`,
   `gpu_runs_ref_mitigations.csv`, `gpu_reference.csv`, the edited
   `overrides_gpu.json`, and `~/fairmind-gpu-power.csv`. Stop the Studio
   afterwards so it stops using credits.
