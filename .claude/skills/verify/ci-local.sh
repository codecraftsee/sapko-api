#!/usr/bin/env bash
# Runs the CI checks on one commit, as GitHub Actions would: a clean checkout without .env.
# Tests run twice, at the same time: on SQLite (what CI runs) and on a throwaway Postgres 16
# container (what production runs). Uncommitted changes are NOT tested.
#
#   .claude/skills/verify/ci-local.sh [ref]      # default HEAD
#   SKIP_POSTGRES=1 .claude/skills/verify/ci-local.sh
#
# Exits non-zero if any step fails. Needs Docker for the Postgres run, and uvx for ruff.
set -uo pipefail

repo=$(git rev-parse --show-toplevel)
ref=${1:-HEAD}
sha=$(git -C "$repo" rev-parse --verify "$ref^{commit}") || exit 2

if [ -x "$repo/venv/Scripts/python.exe" ]; then
  py="$repo/venv/Scripts/python.exe"
elif [ -x "$repo/venv/bin/python" ]; then
  py="$repo/venv/bin/python"
else
  echo "No venv in $repo (see CLAUDE.md, Start Server)." >&2
  exit 2
fi

work=$(mktemp -d)
pg_name="sapko-ci-pg-$$"
pg_port=${PG_PORT:-55432}
cleanup() {
  docker rm -f "$pg_name" >/dev/null 2>&1 || true
  git -C "$repo" worktree remove --force "$work/tree" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT

echo "Commit:  $(git -C "$repo" log -1 --format='%h %s' "$sha")"
if [ "$sha" = "$(git -C "$repo" rev-parse HEAD)" ] &&
  [ -n "$(git -C "$repo" status --porcelain --untracked-files=no)" ]; then
  echo "Note:    the working tree has uncommitted changes; they are not in this run."
fi
git -C "$repo" worktree add -q --detach "$work/tree" "$sha" || exit 2
cd "$work/tree" || exit 2

failed=()

echo
echo "== ruff (pyflakes rules) on Python files changed since origin/main"
base=$(git merge-base origin/main "$sha" 2>/dev/null || echo "")
mapfile -t changed < <(
  [ -n "$base" ] && git diff --name-only --diff-filter=AMR "$base" "$sha" -- '*.py'
)
if [ ${#changed[@]} -eq 0 ]; then
  echo "no changed Python files"
elif ! command -v uvx >/dev/null; then
  echo "uvx not found; skipped"
else
  uvx ruff check --select F --output-format concise "${changed[@]}" || failed+=("ruff")
fi

pytest_args=(-q -p no:warnings --durations=10)

# SQLite, like CI (conftest defaults DATABASE_URL to ./test_sapko.db in the checkout).
( "$py" -m pytest "${pytest_args[@]}" >"$work/sqlite.log" 2>&1; echo $? >"$work/sqlite.rc" ) &
sqlite_pid=$!

pg_rc=skip
if [ -z "${SKIP_POSTGRES:-}" ]; then
  if docker run -d --rm --name "$pg_name" -e POSTGRES_USER=sapko -e POSTGRES_PASSWORD=sapko \
    -e POSTGRES_DB=sapko_test -p "127.0.0.1:$pg_port:5432" postgres:16-alpine >/dev/null 2>"$work/pg.err"; then
    for _ in $(seq 1 30); do
      docker exec "$pg_name" pg_isready -U sapko -d sapko_test >/dev/null 2>&1 && break
      sleep 1
    done
    # A separate upload dir and SQLite file are not needed: conftest makes a temp upload dir per
    # process, and DATABASE_URL points this run at Postgres.
    DATABASE_URL="postgresql://sapko:sapko@127.0.0.1:$pg_port/sapko_test" \
      "$py" -m pytest "${pytest_args[@]}" -p no:cacheprovider >"$work/pg.log" 2>&1
    pg_rc=$?
  else
    echo "Could not start Postgres: $(cat "$work/pg.err")" >"$work/pg.log"
    pg_rc=docker
  fi
fi

wait "$sqlite_pid"
sqlite_rc=$(cat "$work/sqlite.rc")

summary() { grep -E '^(FAILED|ERROR) |[0-9]+ (passed|failed|error)|slowest|^[0-9.]+s (call|setup|teardown)' "$1"; }

echo
echo "== pytest (SQLite)"
if [ "$sqlite_rc" = 0 ]; then summary "$work/sqlite.log"; else cat "$work/sqlite.log"; failed+=("pytest sqlite"); fi

echo
echo "== pytest (Postgres 16)"
case $pg_rc in
  skip) echo "skipped (SKIP_POSTGRES)" ;;
  0) summary "$work/pg.log" ;;
  *) cat "$work/pg.log"; failed+=("pytest postgres") ;;
esac

echo
if [ ${#failed[@]} -eq 0 ]; then
  echo "== ALL GREEN"
else
  echo "== FAILED: ${failed[*]}"
  exit 1
fi
