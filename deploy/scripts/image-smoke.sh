#!/usr/bin/env bash
# Smoke test a built Stonks image before it may be merged or pushed.
#
#   bash deploy/scripts/image-smoke.sh IMAGE
#
# Checks, in order:
#   1. size: the image is at most IMAGE_MAX_MB (default 1536, 1.5 GB);
#   2. it starts under an init (compose.pc.yaml sets init: true) and turns
#      healthy;
#   3. `stonks db init` runs in its own container (serve holds the lake);
#   4. the console and the licence notices are built in, and the app runs
#      as uid 10001;
#   5. `docker stop` ends the app by itself: exit code 0 or 143 (SIGTERM
#      handled), never 137 (SIGKILL after the grace period), no OOM kill,
#      and well inside the grace period. Under Compose the api drains on
#      SIGTERM (stop_grace_period 12m); with nothing running the drain is
#      empty, so the exit must be quick.
#
# Used by the "image" job in ci.yml (pull requests) and by images.yml before
# the main-branch push. Needs only docker.
set -euo pipefail

IMAGE="${1:?usage: image-smoke.sh IMAGE}"
IMAGE_MAX_MB="${IMAGE_MAX_MB:-1536}"
STOP_GRACE_SECONDS="${STOP_GRACE_SECONDS:-120}"
NAME="stonks-smoke-$$"
CONFIG="$(mktemp)"

summary() {
  if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
    echo "$1" >> "$GITHUB_STEP_SUMMARY"
  fi
  echo "$1"
}

cleanup() {
  docker rm -f "$NAME" > /dev/null 2>&1 || true
  rm -f "$CONFIG"
}
trap cleanup EXIT

# ---- 1. Size budget ----------------------------------------------------------
bytes="$(docker image inspect -f '{{.Size}}' "$IMAGE")"
mb=$((bytes / 1024 / 1024))
summary "Image size: ${mb} MB (budget ${IMAGE_MAX_MB} MB)"
if [ "$mb" -gt "$IMAGE_MAX_MB" ]; then
  echo "::error::Image is ${mb} MB, over the ${IMAGE_MAX_MB} MB budget (docs/images.md)"
  exit 1
fi

# ---- 2. Starts and turns healthy ---------------------------------------------
# The shipped config, without the wait for a trading run that is due soon: in
# the quarter of an hour before the tick, a stop is refused on purpose, and
# this check would fail by the time of day.
docker run --rm "$IMAGE" cat config/default.toml \
  | sed 's/^trading_lead_minutes = .*/trading_lead_minutes = 0/' > "$CONFIG"
grep -q '^trading_lead_minutes = 0$' "$CONFIG"
chmod 644 "$CONFIG"
docker run -d --init --name "$NAME" -e STONKS_API_TOKEN=ci \
  -v "$CONFIG:/app/config/default.toml:ro" "$IMAGE" > /dev/null
status=starting
for _ in $(seq 1 40); do
  status="$(docker inspect -f '{{.State.Health.Status}}' "$NAME")"
  [ "$status" = healthy ] && break
  sleep 3
done
docker logs "$NAME" 2>&1 | tail -n 20
if [ "$status" != healthy ]; then
  echo "::error::Container did not turn healthy (status ${status})"
  exit 1
fi

# ---- 3. Migrations in their own container ------------------------------------
docker run --rm "$IMAGE" stonks db init

# ---- 4. Console, notices and user ------------------------------------------
docker exec "$NAME" test -f /app/web/dist/index.html
docker exec "$NAME" test -s /app/THIRD_PARTY_LICENSES.txt
docker exec "$NAME" test -f /app/THIRD_PARTY_NOTICES.md
docker exec "$NAME" test -f /app/web/dist/3rdpartylicenses.txt
docker exec "$NAME" sh -c 'test "$(id -u)" = 10001'

# ---- 5. docker stop ends the app by itself -----------------------------------
start="$(date +%s)"
docker stop -t "$STOP_GRACE_SECONDS" "$NAME" > /dev/null
elapsed=$(($(date +%s) - start))
code="$(docker inspect -f '{{.State.ExitCode}}' "$NAME")"
oom="$(docker inspect -f '{{.State.OOMKilled}}' "$NAME")"
docker logs "$NAME" 2>&1 | tail -n 10
summary "docker stop: exit code ${code} after ${elapsed} s (grace ${STOP_GRACE_SECONDS} s)"
if [ "$oom" != false ]; then
  echo "::error::The container was OOM killed"
  exit 1
fi
if [ "$code" = 137 ] || [ "$elapsed" -ge "$STOP_GRACE_SECONDS" ]; then
  echo "::error::docker stop had to kill the app (exit ${code} after ${elapsed} s): SIGTERM must end it"
  exit 1
fi
if [ "$code" != 0 ] && [ "$code" != 143 ]; then
  echo "::error::The app exited with code ${code} on SIGTERM, expected 0 or 143"
  exit 1
fi
echo "image smoke test passed"
