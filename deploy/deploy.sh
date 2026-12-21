#!/usr/bin/env bash
# Deploys one commit of main on the production server and rolls back if it fails.
#
# Run only by /usr/local/bin/sapko-deploy (deploy/sapko-deploy), which has already checked
# the commit, takes this script from that commit and runs it as the systemd unit
# `sapko-deploy`. Arguments: <commit sha> [--schema-applied].
#
# The wrapper passes this script to systemd-run as an argument, and systemd replaces every
# brace-form variable in it with its own (empty) environment value before bash sees it. So this
# script must never write a dollar sign followed by a brace; tests/test_deploy_script.py checks.
set -euo pipefail

APP_DIR=/opt/sapko-api
HEALTH_WAIT_S=180

compose() {
  docker compose -f docker-compose.prod.yml "$@"
}

main() {
  local target=$1 schema_applied=
  if [ $# -ge 2 ]; then schema_applied=$2; fi
  cd "$APP_DIR"

  if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
    git status --short
    fail "Uncommitted changes in $APP_DIR. Nothing was changed."
  fi

  local old
  old=$(git rev-parse HEAD)
  echo "Running: $(git log -1 --format='%h %s' "$old")"
  echo "Target:  $(git log -1 --format='%h %s' "$target")"

  # There is no Alembic: startup creates missing tables but never changes existing ones.
  # New model files (new tables) are fine; a changed one may need an ALTER TABLE first.
  if [ "$schema_applied" != --schema-applied ] &&
    ! git diff --quiet --diff-filter=MDR "$old" "$target" -- app/models; then
    git diff --stat --diff-filter=MDR "$old" "$target" -- app/models
    fail "Existing models changed. Apply the schema change by hand, then run on the server:" \
      "sapko-deploy $target --schema-applied. Nothing was changed."
  fi

  git checkout -q main
  git merge -q --ff-only "$target"
  # From here on, any failure (build, start, health) rolls back.
  if apply "$old" "$target"; then
    docker image prune -f >/dev/null || true
    echo "Deployed: $(git log -1 --format='%h %s')"
    return 0
  fi

  compose logs --tail 50 api || true
  echo "The new version failed. Rolling back to $(git log -1 --format='%h %s' "$old")."
  git reset -q --hard "$old"
  if apply "$target" "$old"; then
    fail "Rolled back; production runs $(git log -1 --format='%h %s')."
  fi
  fail "The rollback failed too. Check the server now."
}

# Bring the running services from version $1 to the checked-out version $2.
apply() {
  local from=$1 to=$2
  if changed "$from" "$to" docker-compose.prod.yml; then
    compose up -d --build || return 1  # recreates every service whose config changed
  else
    compose up -d --build api || return 1
  fi
  # Caddy mounts the Caddyfile as a single file: it only sees a new one after a recreate.
  if changed "$from" "$to" deploy/Caddyfile; then
    compose up -d --force-recreate caddy || return 1
  fi
  wait_healthy
}

changed() {
  ! git diff --quiet "$1" "$2" -- "$3"
}

wait_healthy() {
  local id status=missing waited=0
  while [ "$waited" -lt "$HEALTH_WAIT_S" ]; do
    id=$(compose ps -q api)
    status=$(docker inspect -f '{{.State.Health.Status}}' "$id" 2>/dev/null || echo missing)
    [ "$status" = healthy ] && return 0
    sleep 5
    waited=$((waited + 5))
  done
  echo "API health after $HEALTH_WAIT_S s: $status"
  return 1
}

fail() {
  echo "Deploy failed: $*"
  exit 1
}

main "$@"
