#!/usr/bin/env bash
# Preserve the entry point installed by fairmind-deploy.service.
set -euo pipefail
cd "$(dirname "$0")"
exec python3 -B rollout.py "$@"
