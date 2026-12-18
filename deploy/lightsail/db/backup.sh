#!/usr/bin/env bash
# Run with no arguments on the DB host. Run "verify" on a separate drill host.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
# shellcheck disable=SC1091
[ ! -f .env ] || . ./.env
remote="${BACKUP_REMOTE:-}"
remote="${remote%/}"
scratch=""
container=""
part=""

cleanup() {
  if [ -n "$container" ]; then docker rm -f -v "$container" >/dev/null || echo "Check drill container cleanup" >&2; fi
  if [ -n "$scratch" ]; then rm -rf -- "$scratch"; fi
  if [ -n "$part" ]; then rm -f -- "$part"; fi
}
trap cleanup EXIT
trap 'exit 1' INT TERM

require_remote() {
  [[ "$remote" =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.-]*:.+ ]] || {
    echo "Set BACKUP_REMOTE to a configured off-host rclone destination" >&2
    exit 1
  }
}

dump() {
  # shellcheck disable=SC1091
  . ./postgres.env
  local dir="${BACKUP_DIR:-$HOME/backups}" file digest readback
  mkdir -p "$dir"
  file="fairmind-$(date -u +%Y%m%dT%H%M%SZ).dump"
  part="$dir/$file.part"
  docker compose exec -T postgres pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc > "$part"
  test -s "$part"
  mv "$part" "$dir/$file"
  part=""
  # Preserve a useful local copy even if the remote is down or unconfigured.
  local dumps=("$dir"/fairmind-*.dump)
  if (( ${#dumps[@]} > 7 )); then rm -- "${dumps[@]:0:${#dumps[@]}-7}"; fi
  require_remote
  digest=$(sha256sum < "$dir/$file" | cut -d' ' -f1)
  rclone copyto "$dir/$file" "$remote/$file" --immutable
  readback=$(rclone cat "$remote/$file" | sha256sum | cut -d' ' -f1)
  [ "$digest" = "$readback" ] || { echo "Remote dump checksum mismatch" >&2; exit 1; }
  # Publish the completion marker last, after reading the entire remote object.
  scratch=$(mktemp -d)
  printf '%s\n' "$digest" > "$scratch/digest"
  rclone copyto "$scratch/digest" "$remote/$file.sha256" --immutable
  echo "Verified remote copy $file ($(wc -c < "$dir/$file") bytes, sha256 $digest)"
}

verify() {
  [ ! -f postgres.env ] || { echo "Use an isolated restore host without postgres.env" >&2; exit 1; }
  require_remote
  [[ "${VERIFY_BACKEND_IMAGE:-}" =~ ^[^@]+@sha256:[a-f0-9]{64}$ ]] ||
    { echo "Set VERIFY_BACKEND_IMAGE to the accepted backend image by digest" >&2; exit 1; }
  local marker file digest started
  started=$(date +%s)
  marker=$(rclone lsf "$remote" --files-only --include 'fairmind-*.dump.sha256' |
    sed -nE '/^fairmind-[0-9]{8}T[0-9]{6}Z\.dump\.sha256$/p' | LC_ALL=C sort | tail -n 1)
  [ -n "$marker" ] || { echo "No complete remote backup" >&2; exit 1; }
  file=${marker%.sha256}
  python3 - "$file" "${MAX_BACKUP_AGE_HOURS:-30}" <<'PY'
from datetime import datetime, timezone
import sys
stamp = datetime.strptime(sys.argv[1], "fairmind-%Y%m%dT%H%M%SZ.dump").replace(tzinfo=timezone.utc)
age = (datetime.now(timezone.utc) - stamp).total_seconds()
if not 0 <= age <= 3600 * int(sys.argv[2]):
    sys.exit(f"Remote backup timestamp outside the required window ({age:.0f}s)")
print(f"Checking {sys.argv[1]}, age {age:.0f}s")
PY
  scratch=$(mktemp -d)
  digest=$(rclone cat "$remote/$marker")
  rclone cat "$remote/$file" > "$scratch/db.dump"
  [[ "$digest" =~ ^[a-f0-9]{64}$ ]] && [ "$digest" = "$(sha256sum < "$scratch/db.dump" | cut -d' ' -f1)" ] ||
    { echo "Remote backup checksum mismatch" >&2; exit 1; }

  # A fresh, network-isolated server with its own anonymous volume. Only the
  # verification container shares its loopback interface. Never drop a DB.
  container=$(docker run -d --rm --network none -e POSTGRES_USER=fairmind -e POSTGRES_DB=fairmind \
    -e POSTGRES_HOST_AUTH_METHOD=trust postgres:18-alpine -c listen_addresses=127.0.0.1)
  for _ in $(seq 1 60); do
    if docker exec "$container" pg_isready -h 127.0.0.1 -U fairmind -d fairmind >/dev/null; then break; fi
    sleep 1
  done
  # Catalog verification includes owner identities and grants. Preserve both.
  docker exec -i "$container" pg_restore --exit-on-error \
    -U fairmind -d fairmind < "$scratch/db.dump"
  docker exec -i "$container" psql -X -v ON_ERROR_STOP=1 -U fairmind -d fairmind <<'SQL'
SELECT (SELECT count(*) FROM governance_ai_systems) AS systems,
       (SELECT count(*) FROM governance_evidence) AS evidence,
       (SELECT count(*) FROM ledger_entries) AS ledger_entries;
SQL
  docker run --rm -i --network "container:$container" -e ENVIRONMENT=development \
    -e ASSURANCE_V2_ENABLED=true -e ASSURANCE_MIGRATION_SCHEMA=public \
    -e DATABASE_URL=postgresql://fairmind@127.0.0.1/fairmind "$VERIFY_BACKEND_IMAGE" python - <<'PY'
import subprocess
import sys
from sqlalchemy import text
from database.connection import db_manager
from src.application.services.ledger_service import verify
subprocess.run([sys.executable, "scripts/setup_db.py", "verify"], check=True)
with db_manager.SessionLocal() as session:
    orgs = session.execute(text("SELECT DISTINCT org_id FROM ledger_entries")).scalars().all()
    for org in orgs:
        if not verify(session, org)["valid"]:
            sys.exit("Restored ledger verification failed")
    print(f"Verified {len(orgs)} organization ledgers")
PY
  echo "Restored and checked $file in $(($(date +%s) - started)) seconds"
}

case "${1:-dump}" in
  dump) dump ;;
  verify) verify ;;
  *) echo "Usage: backup.sh [dump|verify]" >&2; exit 2 ;;
esac
