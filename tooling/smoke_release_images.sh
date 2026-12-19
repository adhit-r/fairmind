#!/usr/bin/env bash
# Run candidate images on disposable data. Optional Chromium checks expose only Next.js on loopback.
set -euo pipefail
backend=${1:?backend image}
frontend=${2:?frontend image}
name="fm-smoke-$$"
db="$name-db"
api="$name-api"
web="$name-web"
cleanup() {
    docker rm -fv "$api" "$web" "$db" >/dev/null 2>&1 || true
    docker network rm "$name" >/dev/null 2>&1 || true
    if [[ ${CHECK_BROWSER:-} == 1 ]]; then
        docker network rm "$name-browser" >/dev/null 2>&1 || true
    fi
}
trap cleanup EXIT
docker network create --internal "$name" >/dev/null
docker run -d --name "$db" --network "$name" -e POSTGRES_USER=fairmind -e POSTGRES_DB=fairmind_e2e \
    -e POSTGRES_HOST_AUTH_METHOD=trust postgres:18 >/dev/null
for _ in {1..60}; do
    if docker exec "$db" pg_isready -q -h 127.0.0.1 -U fairmind; then break; fi
    sleep 1
done
docker exec "$db" pg_isready -h 127.0.0.1 -U fairmind
export CHECK_EMAIL=check@example.com
CHECK_PASSWORD=$(openssl rand -hex 20)
SECRET_KEY=$(openssl rand -hex 32)
JWT_SECRET=$(openssl rand -hex 32)
export CHECK_PASSWORD SECRET_KEY JWT_SECRET
opts=(--network "$name" -e "DATABASE_URL=postgresql://fairmind@$db:5432/fairmind_e2e"
      -e ENVIRONMENT=production -e SECRET_KEY -e JWT_SECRET -e ASSURANCE_MIGRATION_SCHEMA=public)
docker run --rm "$backend" python -m pip check
if [[ ${CHECK_BROWSER:-} == 1 ]]; then
    # The browser reaches only Next.js through a random runner-local port.
    # The API and PostgreSQL stay on the isolated internal network.
    docker network create "$name-browser" >/dev/null
    docker run -d --name "$web" --network "$name-browser" -p 127.0.0.1::3000 \
        -e "BACKEND_INTERNAL_URL=http://$api:8000" "$frontend" >/dev/null
    docker network connect "$name" "$web"
else
    docker run -d --name "$web" --network "$name" -e "BACKEND_INTERNAL_URL=http://$api:8000" "$frontend" >/dev/null
fi
for enabled in false true; do
    echo "Testing production images with ASSURANCE_V2_ENABLED=$enabled"
    docker run --rm "${opts[@]}" -e ASSURANCE_V2_ENABLED="$enabled" "$backend" python scripts/setup_db.py
    if [[ $enabled == false ]]; then
        docker run --rm "${opts[@]}" -e CHECK_EMAIL -e CHECK_PASSWORD "$backend" python -m tests.e2e.release_journey seed
    fi
    docker run -d --name "$api" "${opts[@]}" -e ASSURANCE_V2_ENABLED="$enabled" "$backend" >/dev/null
    for _ in {1..60}; do
        if docker exec "$api" curl -fs --max-time 3 http://127.0.0.1:8000/health/ready >/dev/null; then break; fi
        sleep 2
    done
    if ! docker exec "$api" curl -fsS --max-time 3 http://127.0.0.1:8000/health/ready; then
        docker logs --tail 60 "$api"
        exit 1
    fi
    result=$(docker run --rm --network "container:$web" -e E2E_BASE_URL=http://127.0.0.1:3000 \
        -e CHECK_EMAIL -e CHECK_PASSWORD "$backend" python -m tests.e2e.release_journey check)
    printf '%s\n' "$result"
    if [[ ${CHECK_BROWSER:-} == 1 && $enabled == true ]]; then
        # All requests share one proxy address. Leave the API suite's 60-second
        # request window before exercising the normal browser budget.
        sleep 61
        E2E_BASE_URL="http://$(docker port "$web" 3000/tcp)" \
            BROWSER_FIXTURE="$(sed -n 's/^BROWSER_FIXTURE=//p' <<<"$result")" \
            node apps/frontend/tests/release-browser.mjs
    fi
    docker stop --time 30 "$api" >/dev/null
    # Uvicorn may propagate SIGTERM after completing lifespan shutdown.
    case "$(docker inspect --format '{{.State.ExitCode}}' "$api")" in
        0|143) ;;
        *) echo "Backend did not shut down cleanly" >&2; exit 1 ;;
    esac
    docker rm -v "$api" >/dev/null
done
