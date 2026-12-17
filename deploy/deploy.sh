#!/usr/bin/env bash
# Deploys origin/main on the production server: pull, rebuild the API, wait until it is
# healthy, and roll back to the previous version if it isn't.
#
# GitHub Actions runs it over SSH with a key whose only allowed command is
# /usr/local/bin/sapko-deploy (deploy/sapko-deploy). That wrapper reads this file from
# origin/main and runs it whole, so a deploy always uses the script of the version it
# deploys, and pulling cannot change the script while it runs.
set -euo pipefail

APP_DIR=/opt/sapko-api
COMPOSE=(docker compose -f docker-compose.prod.yml)
HEALTH_WAIT_S=180

main() {
  cd "$APP_DIR"
  exec 9>/var/lock/sapko-deploy.lock
  flock -n 9 || fail "Another deploy is running."

  if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
    git status --short >&2
    fail "Uncommitted changes in $APP_DIR. Nothing was changed."
  fi

  git fetch -q origin main
  local old new
  old=$(git rev-parse HEAD)
  new=$(git rev-parse origin/main)
  echo "Running: $(git log -1 --format='%h %s' "$old")"
  echo "Target:  $(git log -1 --format='%h %s' "$new")"

  # There is no Alembic: startup only creates missing tables, never new columns.
  if ! git diff --quiet "$old" "$new" -- app/models; then
    git diff --stat "$old" "$new" -- app/models >&2
    fail "Models changed. Apply the schema change by hand, then deploy manually. Nothing was changed."
  fi

  git checkout -q main
  git merge -q --ff-only "$new"
  "${COMPOSE[@]}" up -d --build api

  if wait_healthy; then
    docker image prune -f >/dev/null
    echo "Deployed: $(git log -1 --format='%h %s')"
    return 0
  fi

  "${COMPOSE[@]}" logs --tail 50 api >&2 || true
  echo "The new version is not healthy. Rolling back to $(git log -1 --format='%h' "$old")." >&2
  git reset -q --hard "$old"
  "${COMPOSE[@]}" up -d --build api
  if wait_healthy; then
    fail "Rolled back; production runs $(git log -1 --format='%h %s')."
  fi
  fail "The rollback is not healthy either. Check the server now."
}

wait_healthy() {
  local id status="missing" waited=0
  while [ "$waited" -lt "$HEALTH_WAIT_S" ]; do
    id=$("${COMPOSE[@]}" ps -q api)
    status=$(docker inspect -f '{{.State.Health.Status}}' "$id" 2>/dev/null || echo missing)
    [ "$status" = healthy ] && return 0
    sleep 5
    waited=$((waited + 5))
  done
  echo "API health after ${HEALTH_WAIT_S}s: $status" >&2
  return 1
}

fail() {
  echo "Deploy failed: $*" >&2
  exit 1
}

main "$@"
