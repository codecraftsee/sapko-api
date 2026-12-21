#!/usr/bin/env bash
# Checks that a hand-written schema change brings production's schema to what the branch's
# models create. In a throwaway Postgres 16 container:
#   old = schema from the models of <base> (default origin/main), plus the SQL file
#   new = schema from the models in the working tree
# then compares columns, indexes, constraints and enum values. No output after "== diff" and exit 0
# means they match.
#
#   .claude/skills/schema-change/schema-check.sh <change.sql> [base]
set -uo pipefail

sql_file=${1:?usage: schema-check.sh <change.sql> [base]}
base=${2:-origin/main}
repo=$(git rev-parse --show-toplevel)
sql_file=$(cd "$(dirname "$sql_file")" && pwd)/$(basename "$sql_file")
[ -f "$sql_file" ] || { echo "No file $sql_file" >&2; exit 2; }

if [ -x "$repo/venv/Scripts/python.exe" ]; then py="$repo/venv/Scripts/python.exe"; else py="$repo/venv/bin/python"; fi

work=$(mktemp -d)
name="sapko-schema-pg-$$"
port=${PG_PORT:-55433}
cleanup() {
  docker rm -f "$name" >/dev/null 2>&1 || true
  git -C "$repo" worktree remove --force "$work/base" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT

docker run -d --rm --name "$name" -e POSTGRES_USER=sapko -e POSTGRES_PASSWORD=sapko \
  -e POSTGRES_DB=old -p "127.0.0.1:$port:5432" postgres:16-alpine >/dev/null || exit 2
for _ in $(seq 1 30); do docker exec "$name" pg_isready -U sapko -d old >/dev/null 2>&1 && break; sleep 1; done
sleep 1
docker exec "$name" createdb -U sapko new || exit 2

create_all='import app.models; from app.database import Base, engine; Base.metadata.create_all(engine)'
url="postgresql://sapko:sapko@127.0.0.1:$port"

git -C "$repo" worktree add -q --detach "$work/base" "$base" || exit 2
(cd "$work/base" && DATABASE_URL="$url/old" SECRET_KEY=x "$py" -c "$create_all") || exit 2
(cd "$repo" && DATABASE_URL="$url/new" SECRET_KEY=x "$py" -c "$create_all") || exit 2

echo "== applying $(basename "$sql_file") to the $base schema"
docker exec -i "$name" psql -q -U sapko -d old -v ON_ERROR_STOP=1 <"$sql_file" || { echo "The SQL failed."; exit 1; }
echo "== applying it a second time (must be safe to re-run)"
docker exec -i "$name" psql -q -U sapko -d old -v ON_ERROR_STOP=1 <"$sql_file" || { echo "The SQL is not safe to run twice."; exit 1; }

q="
select 'column', table_name, column_name, data_type, coalesce(character_maximum_length::text, ''),
       is_nullable, coalesce(column_default, '')
  from information_schema.columns where table_schema = 'public'
union all
select 'index', tablename, indexname, indexdef, '', '', '' from pg_indexes where schemaname = 'public'
union all
select 'constraint', conrelid::regclass::text, conname, pg_get_constraintdef(oid), '', '', ''
  from pg_constraint where connamespace = 'public'::regnamespace
union all
select 'enum', t.typname, e.enumlabel, '', '', '', ''
  from pg_enum e join pg_type t on t.oid = e.enumtypid
order by 1, 2, 3"
docker exec "$name" psql -U sapko -d old -AtF ' | ' -c "$q" >"$work/old.txt"
docker exec "$name" psql -U sapko -d new -AtF ' | ' -c "$q" >"$work/new.txt"

echo "== diff (< after the SQL, > the branch's models)"
if diff "$work/old.txt" "$work/new.txt"; then
  echo "== MATCH"
else
  echo "== MISMATCH"
  exit 1
fi
