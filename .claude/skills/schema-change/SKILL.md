---
name: schema-change
description: Change the database schema of this API safely without Alembic — model edit, backward-compatible SQL for Postgres, local SQLite, the stopped deploy, a backup, applying the SQL on production and `sapko-deploy --schema-applied`. Use whenever a file in app/models changes (column, index, constraint, enum value, table), or data needs a backfill.
---

# Schema change

## How the schema gets to production

There is no Alembic. On startup `Base.metadata.create_all()` creates **missing tables** and never
changes an existing one. The tests build a fresh schema from the models every time, so they never
show that production is missing a column: a model change without SQL on production passes CI and
then fails at runtime.

`deploy/deploy.sh` guards this: when an **existing** file in `app/models` changed (modified,
deleted or renamed), the deploy after the merge stops with "Existing models changed" and changes
nothing. A new model file (a new table) deploys on its own, but registering it in
`app/models/__init__.py` modifies that file, so it stops too; then there is just no SQL to apply.

## 1. Keep the running version working

The API is one container. Between applying the SQL and the new container starting, the **old code
runs against the new schema**, and if the deploy rolls back it keeps doing so. So:

- **Add** columns nullable or with a server default (`server_default=` in the model too). Never
  `NOT NULL` without a default on a table with rows.
- **No rename or drop** of a column the running code uses. Add the new one, write both, switch the
  reads, drop the old one in a later PR.
- **Enums:** `Enum(SomeEnum)` is a native Postgres type named after the class in lower case
  (`userrole`, `urgentstatus`; check with `\dT+`), holding the member **names** (`ADMIN`, not
  `admin`). A new member needs `ALTER TYPE <type> ADD VALUE IF NOT EXISTS '<NAME>';`. Removing or
  renaming one is not supported in place: avoid it.
- **Indexes:** the tables are small; a plain `CREATE INDEX IF NOT EXISTS` is fine. Name it as
  SQLAlchemy does: `ix_<table>_<column>`.
- **Backfills:** one set-based `UPDATE` in SQL, not row by row from Python.

## 2. Write the SQL

Postgres SQL that matches the model exactly (type, length, nullability, default, index), and is
safe to run twice. For example:

```sql
ALTER TABLE urgent_requests ADD COLUMN IF NOT EXISTS lat DOUBLE PRECISION;
CREATE INDEX IF NOT EXISTS ix_adoption_listings_updated_at ON adoption_listings (updated_at);
```

`DateTime` columns are `TIMESTAMP WITHOUT TIME ZONE`, `String(n)` is `VARCHAR(n)`, `JSON` is `JSON`.

Save it in the scratchpad and check it with `schema-check.sh` (next to this file; Git Bash, Docker
running):

```bash
.claude/skills/schema-change/schema-check.sh <scratchpad>/change.sql
```

In a throwaway Postgres 16 it builds the schema from `origin/main`'s models, applies the SQL twice
(it must be safe to re-run), builds a second schema from the working tree's models, and compares
columns, indexes, constraints and enum values. `== MATCH` means production will look like the
models after the SQL. Fix any `== MISMATCH` line before the PR. The `verify` skill's Postgres run
then proves the code works on that schema.

Put the SQL in the PR description under **Deploy**, with a one-line reason for each statement.

## 3. Local development

The dev database is SQLite (`sapko.db`, or the `sapko-data` volume with Docker Compose).
`ALTER TABLE … ADD COLUMN` works there; anything else (a type change, a dropped column, a new
constraint) does not. Then delete `sapko.db` and re-seed with the scripts in `scripts/`, after
asking: it holds the user's local test data.

## 4. After the user merges the PR

The deploy job fails on purpose with "Existing models changed". Then, **asking before each step**
(this is production):

1. **Back up** the database first (there is no other backup yet):
   ```bash
   ssh root@api.sapko.rs 'cd /opt/sapko-api && docker compose -f docker-compose.prod.yml exec -T db \
     pg_dump -U sapko sapko | gzip > /root/sapko-before-<what>-$(date +%F-%H%M).sql.gz && ls -lh /root/*.sql.gz | tail -1'
   ```
2. **Apply** the SQL, all or nothing:
   ```bash
   ssh root@api.sapko.rs 'cd /opt/sapko-api && docker compose -f docker-compose.prod.yml exec -T db \
     psql -U sapko -d sapko -v ON_ERROR_STOP=1 -1 -c "<statement 1>" -c "<statement 2>"'
   ```
   `ALTER TYPE … ADD VALUE` cannot share a transaction with statements that use the new value: run it
   on its own, without `-1`.
3. **Check** it: `\d <table>` (or `\dT+ <type>`) shows what the model expects.
4. **Deploy** the merged commit: `ssh root@api.sapko.rs 'sapko-deploy <full sha> --schema-applied'`.
   It prints the result; the full log is `journalctl -u sapko-deploy`.
5. **Confirm** `curl -s https://api.sapko.rs/health`, and look for errors in
   `docker compose -f docker-compose.prod.yml logs api --since 5m`.

If the deploy rolls back, the schema stays: that is why step 1 of this skill keeps it compatible.
