#!/usr/bin/env bash
# GPU calibration run: the fine-tune on CUDA with nvidia-smi sampling GPU power
# alongside it, then codecarbon's GPU energy compared with that log.
# No root needed. See GPU_RUN.md.
#
#   bash research/fairmind-e/measurement/run_with_gpu_reference.sh

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
RESULTS="${REPO_ROOT}/research/fairmind-e/results/measurement"
POWER_LOG="${POWER_LOG:-${HOME}/fairmind-gpu-power.csv}"
RUNS_CSV="${RESULTS}/gpu_runs_ref.csv"
mkdir -p "${RESULTS}"
# A plain `uv run` re-syncs to the default extras and uninstalls torch.
export UV_NO_SYNC=1

command -v nvidia-smi >/dev/null || { echo "nvidia-smi not found: this needs a GPU machine" >&2; exit 1; }
nvidia-smi --query-gpu=name,driver_version,power.limit --format=csv,noheader

nvidia-smi --query-gpu=timestamp,index,power.draw --format=csv,noheader,nounits -lms 200 > "${POWER_LOG}" &
SAMPLER=$!
trap 'kill "${SAMPLER}" 2>/dev/null || true' EXIT
sleep 3

cd "${REPO_ROOT}/apps/backend"
uv run python ../../research/fairmind-e/measurement/harness.py \
    --workload w2 \
    --iterations 5 \
    --region IND \
    --seed 1337 \
    --config-overrides ../../research/fairmind-e/measurement/overrides_gpu.json \
    --gap-seconds "${GAP_SECONDS:-20}" \
    --mitigations \
    --mitigation-iterations "${MITIGATION_ITERATIONS:-5}" \
    --output "${RUNS_CSV}"

sleep 3
kill "${SAMPLER}" 2>/dev/null || true

uv run python ../../research/fairmind-e/measurement/gpu_reference.py \
    --log "${POWER_LOG}" --runs "${RUNS_CSV}" --out "${RESULTS}/gpu_reference.csv"

echo "Artifacts: ${RUNS_CSV}, ${RUNS_CSV%.csv}_mitigations.csv, ${RESULTS}/gpu_reference.csv, ${POWER_LOG}"
