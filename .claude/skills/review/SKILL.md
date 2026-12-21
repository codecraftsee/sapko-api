---
name: review
description: Full review of a change in this API — bugs (code-review), quality (simplify), and performance plus privacy (sync SQLAlchemy queries, blocking work, contact and location data) — for our own branch or someone else's pull request. Use whenever a code review, PR review or "check this change" is asked for, and before shipping.
argument-hint: "[own | <ref, range or PR number>]"
---

# Review a change

A review here is always three passes: **bugs**, **quality**, and **performance and privacy**.
Running only one of them is not a review.

## 1. Work out the target

- No argument, or `own`: the current branch against main — `git diff origin/main...HEAD` plus
  uncommitted changes. Fixes are applied (step 4).
- A ref, a range (`abc123~1..abc123`), or a PR number fetched with
  `git fetch origin pull/<n>/head:refs/remotes/origin/pr-<n>` as `origin/pr-<n>`: **someone else's
  work. Read-only:** never check it out or switch the working branch; read files with
  `git show <ref>:<path>` and diff with `git diff origin/main...<ref>`. No fixes are applied; the
  result is draft comments (step 4).

Save the diff to the scratchpad so the reviewers can read it.

## 2. Run the three passes

Start them together:

- **Bugs:** the `code-review` skill at level `high` on the target.
- **Quality:** the `simplify` skill on the target (reuse, simplification, efficiency, altitude).
  For someone else's work, pass "review only, do NOT apply fixes".
- **Performance and privacy:** one Agent (general-purpose, read-only) with the saved diff and this
  brief:

  > Performance and privacy review only, not general bugs or style, of this diff in the FastAPI +
  > sync SQLAlchemy 2 API at <repo> (SQLite in dev and tests, PostgreSQL 16 in production, one
  > small server). Read code at the reviewed version with `git show <ref>:<path>`; do not check out
  > branches or edit files. Flag, with file, line, a one-line summary and the concrete cost or
  > leak:
  >
  > Performance
  > - a query per row inside a loop (N+1), including lazy loads: `pet.photos`, `listing.pet.owner`,
  >   `request.author` read for each item of a list response. Suggest `selectinload`/`joinedload`;
  > - a list endpoint without `limit`/`offset`, or results loaded whole that should be counted or
  >   filtered in SQL (`len(query.all())`, filtering in Python);
  > - a new filter, join or order without an index (check `index=True` in `app/models/`);
  > - blocking work in an `async def` route (sync DB session, Pillow image processing, file I/O,
  >   bcrypt, HTTP calls): it blocks the event loop for every request. Plain `def` routes run in the
  >   thread pool and are fine;
  > - slow work in the request that could run later: email (Resend) and match notifications belong
  >   in `BackgroundTasks` with a timeout;
  > - schema changes in `app/models/`: anything that would rewrite or lock a table in Postgres.
  >
  > Privacy (rules in `CLAUDE.md`, "Public Data Privacy")
  > - a public GET (no `get_current_user`, or `get_current_user_optional`) that returns `phone`,
  >   `email` or `contact_phone` of an owner or author to anonymous callers;
  > - urgent `lat`/`lng` returned unrounded in a public GET;
  > - a new response schema that nests `UserResponse` or the like and so carries contacts or the
  >   email verification token; a `PUT`/`DELETE` without an owner or admin check;
  > - personal data written to logs.
  >
  > Say "none" for a section when it is clean. Be short.

Wait for all three. Never predict or summarise a pass that has not reported.

## 3. Check the findings

Drop duplicates (the same line or mechanism from two passes). For each remaining finding that
claims a bug, a cost or a leak, check it against the code yourself before reporting it; drop the
ones that do not hold and say so in one line.

## 4. Act on them

**Own work:** fix each confirmed finding, unless the fix changes agreed behaviour or reaches well
outside the diff (then list it as skipped, with the reason). Add a test for each bug fixed, and a
`tests/test_privacy.py` test for each leak. Then run the touched test files; the full run is the
`verify` skill's job.

**Someone else's work:** give paste-ready GitHub review comments, written for the author, most
important first: each with the file and line, what is wrong, the concrete failure or cost, and the
suggested fix. Mark what blocks the merge and what is optional. **Do not post them** anywhere unless
the user asks.

## 5. Report

One line first: clean, or how many findings by severity. Then the findings (or the drafts), then
what was skipped and why. Say which passes found nothing.
