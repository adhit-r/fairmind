#!/usr/bin/env bash
# Called only on main. Publish the pair as a single tiny, non-executable GHCR
# image. A tag for either individual application is never a release signal.
set -euo pipefail

[[ "$GITHUB_SHA" =~ ^[0-9a-f]{40}$ ]]
[[ "$BACKEND_DIGEST" =~ ^sha256:[0-9a-f]{64}$ ]]
[[ "$FRONTEND_DIGEST" =~ ^sha256:[0-9a-f]{64}$ ]]

for attempt in $(seq "${CHECK_TRIES:-100}"); do
  pending=0
  for name in tests e2e-tests; do
    # An API or network error is not a verdict: keep polling until the limit below.
    if ! result="$(gh api "repos/$GITHUB_REPOSITORY/actions/workflows/$name.yml/runs?event=push&branch=main&head_sha=$GITHUB_SHA&per_page=1" |
      jq -er --arg sha "$GITHUB_SHA" '
        .workflow_runs[0] |
        if . == null then "pending"
        elif .head_sha != $sha or .head_branch != "main" or .event != "push" then "mismatch"
        elif .status != "completed" then "pending"
        else .conclusion // "unknown" end')"; then
      result=unreadable
    fi
    case "$result" in
      success) ;;
      pending|unreadable) pending=1 ;;
      *) echo "$name for $GITHUB_SHA ended with $result, withholding release" >&2; exit 1 ;;
    esac
  done
  if [ "$pending" = 0 ]; then
    docker buildx build --platform linux/amd64 --push --provenance=false \
      --tag "ghcr.io/${GITHUB_REPOSITORY%/*}/fairmind-backend:release-$GITHUB_SHA" \
      --label "org.opencontainers.image.revision=$GITHUB_SHA" \
      --label "io.fairmind.backend=$BACKEND_DIGEST" \
      --label "io.fairmind.frontend=$FRONTEND_DIGEST" - <<'DOCKERFILE'
FROM scratch
DOCKERFILE
    exit 0
  fi
  echo "Waiting for Tests and E2E Tests on $GITHUB_SHA (poll $attempt)"
  sleep "${CHECK_PAUSE:-30}"
done
echo "Timed out waiting for checks on $GITHUB_SHA" >&2
exit 1
