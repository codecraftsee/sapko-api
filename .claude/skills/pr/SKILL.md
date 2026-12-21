---
name: pr
description: Take a finished change in this API to a pushed branch and an open GitHub pull request — branch check, review, verify, commit, push, PR text — and never merge it. Use when the user asks to commit, push, finish, ship, open or describe a PR for sapko-api.
argument-hint: "[commit | push | pr]"
---

# Open a pull request

Every change reaches `main` through a GitHub pull request that the user merges. **Never merge into
`main` locally, never push to `main`, and never merge a PR**: merging deploys to production
(`.github/workflows/ci.yml`). With an argument, run only that part: `commit` (steps 3–4), `push`
(step 6), `pr` (step 7).

## Steps

1. **Branch.** Not on `main` (stop and propose a branch from `origin/main`). Names in use:
   `feature/…`, `fix/…`, `ci/…`, `chore/…`. The change is one logical change; mixed work → propose
   separate branches. If the branch's upstream is `origin/main` (from `git switch -c x origin/main`),
   unset it so a plain `git push` can't target main.
2. **Review.** Run the `review` skill on the branch (`own`), unless it already ran on the current
   diff in this session; apply its fixes.
3. **Message.** Draft the commit message in this repo's style (compare
   `git log -5 --no-merges origin/main`): an imperative subject that says what changes for the
   user or the operator, then a blank line and `- ` bullets wrapped at about 76 columns, each
   giving a behaviour and why. End with the attribution trailer Claude Code's instructions give for
   commits.
4. **Commit.** Stage only this change's files, by name; never `git add -A` (`.claude/settings.local.json`,
   `.env`, `sapko.db`, `uploads/` must not go in). A branch may hold several commits; changes after
   a review go in a new commit, subject `Address review: …`. Never amend or force-push a commit that
   is already pushed.
5. **Verify.** Run the `verify` skill on the commit. Everything it flags is fixed now (a new commit,
   then verify again), or the user says it needs no change. Don't continue with a red run.
6. **Push.** Show the message, the file list and the PR title, and ask. Then
   `git push -u origin <branch>` (later pushes: `git push`).
7. **Pull request.** `gh pr create --base main --head <branch> --title … --body-file <scratchpad file>`:
   - **Title** = the commit subject (for several commits, the one that names the change).
   - **Body**: the commit body; **Testing** (the `verify` result: counts on SQLite and Postgres,
     what else was run); **Deploy** when it applies (see below); **Frontend** when the API contract
     changed (endpoint, fields, rules the Angular app in `../sapko` needs); then the attribution
     line Claude Code's instructions give for pull requests.
   - Give the user the PR link. They review and merge it.

## Deploy notes for the PR body

Merging deploys automatically (CI tests, then `sapko-deploy <sha>` on the server; see the README).
Say in **Deploy**:

- **Model files changed** (`git diff --name-only --diff-filter=MDR origin/main...HEAD -- app/models`):
  the deploy will stop with "Existing models changed" and change nothing. Put the SQL to apply and
  the steps from the `schema-change` skill in the body.
- **A new setting** in `app/config.py`: it must be in the server's `/opt/sapko-api/.env` before the
  merge, or the API may not start (the deploy rolls back).
- **`docker-compose.prod.yml` or `deploy/Caddyfile` changed:** those services are recreated.

## After the merge

When the user says it is merged: `gh run list --branch main --limit 1`, then
`gh run watch <id> --exit-status` in the background. Report the deploy result and
`curl -s https://api.sapko.rs/health`. A failed deploy job prints why in the "Deploy the tested
commit" step; a rollback leaves the previous version running.
