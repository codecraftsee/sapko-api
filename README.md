# Šapko API

Backend for **Šapko** — a pet adoption and urgent aid platform for Serbia/Balkans.

Built with FastAPI + SQLAlchemy + PostgreSQL (SQLite for local dev).

## Quick start (Docker)

```bash
docker compose up --build
```

Open http://localhost:8001/docs. Set `API_PORT` to use another host port.

Compose runs a local SQLite database in the `sapko-data` volume, and reloads when files in `app/` change. It disables Resend and Supabase, so emails are logged and uploads stay in the volume.

## Quick start (Windows)

```bash
python -m venv venv
venv/Scripts/pip.exe install -r requirements.txt
cp .env.example .env
venv/Scripts/uvicorn.exe app.main:app --reload --port 8001
venv/Scripts/uvicorn.exe app.main:app --reload --port 8001 2>&1 &
```

Open http://localhost:8001/docs

Default admin: `admin@sapko.rs` / `ChangeMe123!`

## Production (Hetzner)

One server runs `docker-compose.prod.yml`: the API, Postgres, and Caddy, which gets the TLS certificate for `API_DOMAIN`. Only Caddy publishes ports (80 and 443).

1. Point an A record for `api.sapko.rs` at the server, and allow ports 22, 80 and 443 in its firewall.
2. On the server, with Docker installed:

   ```bash
   git clone https://github.com/codecraftsee/sapko-api.git /opt/sapko-api
   cd /opt/sapko-api
   cp .env.production.example .env   # fill in every empty value
   docker compose -f docker-compose.prod.yml up -d --build
   ```

3. Check `https://api.sapko.rs/health`, then log in as the seeded admin and **change its password at once**: the default is public in this README.

To update: `git pull && docker compose -f docker-compose.prod.yml up -d --build`.

Tables are created on startup (`create_all`), which adds new tables but does not alter existing ones. A change to an existing column needs a manual migration.

## Features (MVP)

1. **Adoption listings** — dogs & cats available for adoption
2. **Urgent blood donor matching** — find compatible donors by blood group + location
3. **Donor registry** — pet owners register healthy pets as blood donors
4. **Urgent help board** — food donations, lost pets, injured strays, medical fundraising

See `CLAUDE.md` for full API reference.
# sapko-api
