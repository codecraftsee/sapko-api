---
name: verify
description: Run this API's CI checks locally on a clean checkout (ruff on changed files, all tests on SQLite like CI and on Postgres 16 like production), flag slow new tests, model changes that will stop the deploy, and the definition of done. Use after code changes, before committing or pushing, or when asked to test, verify or check the work.
argument-hint: "[ref]"
---

# Verify the current change

## 1. Run the CI-style check

`ci-local.sh` (next to this file) tests a **commit** in a throwaway worktree without `.env`, as
GitHub Actions does. It runs ruff's pyflakes rules on the Python files changed since `origin/main`,
then the whole test suite twice at the same time: on SQLite (what CI runs) and on a throwaway
`postgres:16-alpine` container (what production runs; tests alone never touch Postgres otherwise).
Uncommitted changes are not in it: commit first (a WIP commit is fine), or say that the run covers
the last commit only.

It takes about 1.5 minutes. Run it in the background, from Git Bash, to a log in the scratchpad and
wait for the completion notification; don't poll:

```bash
.claude/skills/verify/ci-local.sh $ARGUMENTS > <scratchpad>/verify.log 2>&1
```

Docker must be running for the Postgres run. If it is not, run with `SKIP_POSTGRES=1` and say that
Postgres was not tested. Never point the tests at a real database: `tests/conftest.py` drops and
recreates every table.

For a quick loop while coding, run only the touched test file in the working tree:
`venv/Scripts/python.exe -m pytest -q -p no:warnings tests/test_<area>.py`. `conftest.py` blanks
`RESEND_API_KEY` and `SUPABASE_*`, so tests never send real email or upload to a bucket. Keep it
that way: a test that needs those must mock them.

## 2. Read the results

- The script exits non-zero on any failure and names the step (`== ruff`, `== pytest (SQLite)`,
  `== pytest (Postgres 16)`). For a failed test, give its name and the first lines of the
  assertion, not the whole traceback.
- **Fails on Postgres only:** usually a dialect difference SQLite forgives: string vs enum
  comparison, `GROUP BY` strictness, case-sensitive `LIKE` (`ilike` is fine), timezone-aware vs
  naive `DateTime`, ordering of NULLs, `JSON` comparisons, or a string longer than its `String(n)`.
  It is a real production bug, not a flaky test.
- **ruff:** findings are only in files the branch changed. Fix the ones in lines the branch touched;
  mention the rest (one older one exists: the unused `date` import in `app/models/donor.py`, left so
  as not to stop a deploy; fix it with the next real change to that model). There is no formatter
  in this repo; don't reformat files.
- **Test timing:** read the `slowest durations` block. Most tests spend 1–3 s in `setup` (dropping and
  creating tables, bcrypt for the `auth_headers` user); ignore that. Flag a `call` over 3 s in a test
  the branch added or changed (`git diff --name-only origin/main...HEAD -- tests/`). Not a failure; a
  prompt to check for a needless sleep, a real timeout or a slow query. Durations in the thousands
  of seconds mean the machine slept during the run; ignore them.

## 3. Model changes

`git diff --name-only --diff-filter=MDR origin/main...HEAD -- app/models`. Any file listed means the
production deploy **will stop** after the merge until the schema change is applied by hand (see the
`schema-change` skill). Say so, and check the branch has the SQL ready for the PR description. Even
a change with no schema effect (a comment, a relationship, an import in `app/models/__init__.py`)
stops it.

## 4. Definition of done

Check the branch diff (`git diff origin/main...HEAD` plus uncommitted and untracked files):

- **Tests for new behaviour:** code in `app/` changed with no change in `tests/`. Flag it; fine for a
  pure refactor.
- **Privacy rules:** a change to a public GET (adoption, urgent, potential matches) keeps the rules
  in "Public Data Privacy" in `CLAUDE.md` (contacts nulled for anonymous callers, coordinates
  rounded), and has a test in `tests/test_privacy.py`.
- **Docs:** for each that the diff touches, say concretely what is stale:
  - `CLAUDE.md`: API Surface (new or changed routes), Key Files, Public Data Privacy, Blood Matching
    Rules;
  - `README.md`: quick start, production and deploy sections;
  - `.env.example` and `.env.production.example`: a new setting in `app/config.py`.
- **Frontend:** a changed request or response shape needs the Angular app in `../sapko`
  (`src/app/core/models/`, services) updated too. Name what changes there.

These are prompts for the user, not failures. Don't edit to fix them without approval.

## 5. Report

One line first: all green, or what failed. Then a short table (ruff, tests on SQLite, tests on
Postgres, model changes), the failures, slow tests, and the definition-of-done flags.
