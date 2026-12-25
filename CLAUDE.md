# Šapko API — Claude Instructions

## Tech Stack
- **Framework**: FastAPI
- **Database**: SQLite (local dev) / PostgreSQL (prod)
- **ORM**: SQLAlchemy 2.x
- **Auth**: JWT (access + refresh tokens) via python-jose, bcrypt via passlib
- **Validation**: Pydantic v2

## Start Server (Windows)
```bash
python -m venv venv
venv/Scripts/pip.exe install -r requirements.txt
cp .env.example .env
venv/Scripts/uvicorn.exe app.main:app --reload --port 8001
```

## User Roles
| Role | Description |
|------|-------------|
| `admin` | Full access, moderation, user management |
| `shelter` | Verified shelter — can post adoption listings and urgent requests |
| `vet` | Verified vet — can see donor registry, post urgent blood requests |
| `user` | Default — can adopt, register donor pets, post urgent aid |

## API Surface

- `POST /api/auth/register` — self-register (role `user`); requires `accept_privacy: true`
- `POST /api/auth/login` · `POST /api/auth/refresh` · `PUT /api/auth/change-password` · `GET /api/auth/me`
- `GET|PUT /api/users/me`, `DELETE /api/users/me` (body `{password}`: deletes the account and all its data)
- `GET|POST /api/pets`, `GET|PUT|DELETE /api/pets/{id}`, `POST /api/pets/{id}/photos`, `DELETE /api/pets/{id}/photos/{photo_id}`, `POST /api/pets/{id}/photos/{photo_id}/cover`
- `GET|POST /api/adoption`, `GET /api/adoption/mine`, `GET|PUT|DELETE /api/adoption/{id}`
- `GET|POST /api/donors`, `GET /api/donors/mine`, `PUT|DELETE /api/donors/{id}`
- `GET|POST /api/urgent`, `GET /api/urgent/mine`, `GET|PUT|DELETE /api/urgent/{id}`, `POST /api/urgent/{id}/photos`, `DELETE /api/urgent/{id}/photos/{photo_id}`, `POST /api/urgent/{id}/photos/{photo_id}/cover`
- `GET|POST /api/messages`, `GET /api/messages/inbox`, `/sent`, `PUT /api/messages/{id}/read`
- `GET /api/admin/users`, `PUT /api/admin/users/{id}/verify|role`, `PUT /api/admin/urgent|adoption/{id}/close`

## Key Files
- `app/main.py` — app entry, CORS, static uploads, admin seed
- `app/config.py` — pydantic-settings, reads `.env`
- `app/database.py` — SQLAlchemy engine/session (SQLite or PostgreSQL)
- `app/dependencies.py` — auth deps (`get_current_user`, `require_admin`, `require_admin_or_vet`)
- `app/services/auth.py` — JWT + bcrypt helpers
- `app/services/storage.py` — image upload (JPEG/PNG/WebP in, max 8MB) → re-encoded WebP ≤1600px, metadata stripped; max 6 photos per pet/urgent request
- `app/services/email.py` — SMTP sender (stubs to log if unconfigured)
- `app/services/matching.py` — blood-donor matching + notification
- `app/services/accounts.py` — account deletion: deletes every row that belongs to the user explicitly (SQLite ignores ON DELETE CASCADE)

## Public Data Privacy
- Public GETs (adoption list/detail, urgent list/detail, potential-matches `other`) null out `owner`/`author` `phone`+`email` and urgent `contact_phone` for anonymous callers (`get_current_user_optional`)
- Urgent `lat`/`lng` are rounded to 3 decimals in public GETs; the DB and matching use exact values. Own-data responses (create/update/`mine`) are exact
- The frontend's privacy policy page (`/privatnost` in `../sapko`) describes what we store, who sees it and which services process it. Update it when that changes: a new kind of personal data, a new public field, a new outside service
- A new table holding user data must also be deleted in `app/services/accounts.py`; `tests/test_account.py` checks nothing is left

## Blood Matching Rules
- Dogs: DEA 1.1- is universal donor; DEA 1.1+ recipient accepts + and -
- Cats: must match exactly (A, B); AB recipients can accept A or B
- Donors with `UNKNOWN` blood group are always included — vets can test on demand

## Admin account
- No password lives in the code. On startup the API creates the user in `ADMIN_EMAIL` / `ADMIN_PASSWORD` (12+ characters) if it doesn't exist; it never changes an existing user
- Change a password on the server: `python -m app.scripts.set_password <email>` (inside the API container in production)
- The API refuses to start on Postgres with an empty or default `SECRET_KEY`

## Workflow skills (`.claude/skills/`)
- `verify` — CI checks on a clean checkout: ruff on changed files, tests on SQLite and on Postgres 16 (Docker)
- `review` — bugs, quality, and performance plus privacy passes; fixes our own branch, drafts comments for others'
- `schema-change` — any change in `app/models`: compatible SQL, `schema-check.sh`, backup, `sapko-deploy <sha> --schema-applied`
- `pr` — review, verify, commit, push and open a PR to `main`; never merge (merging deploys)

## Known Issues
- **passlib + bcrypt 5.x incompatibility**: pin `bcrypt<4.1` in requirements.txt
