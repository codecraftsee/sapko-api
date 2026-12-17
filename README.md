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

Tables are created on startup (`create_all`), which adds new tables but does not alter existing ones. A change to an existing column needs a manual migration.

### Deploys

Merging into `main` deploys automatically. The GitHub Actions workflow `.github/workflows/ci.yml` runs the tests on every pull request and push. After a push to `main` it also SSHes into the server and runs `deploy/deploy.sh`, which:

1. pulls `main` and rebuilds the API container;
2. waits up to 3 minutes for the container to be healthy;
3. rolls back to the previous version if it doesn't get healthy.

It refuses to deploy, and changes nothing, in three cases: `app/models` changed (apply the schema change by hand first), the server checkout has local changes, or another deploy is running. To deploy again without a new commit, run the workflow by hand ("Run workflow" on the Actions tab).

The deploy key can run only `/usr/local/bin/sapko-deploy` (a copy of `deploy/sapko-deploy`); it has no shell. Repository secrets:

- `DEPLOY_SSH_KEY`: the private key.
- `DEPLOY_HOST`: the server.
- `DEPLOY_KNOWN_HOSTS`: the server's pinned SSH host key.

A manual deploy on the server does the same: `/usr/local/bin/sapko-deploy`.

## Features (MVP)

1. **Adoption listings** — dogs & cats available for adoption
2. **Urgent blood donor matching** — find compatible donors by blood group + location
3. **Donor registry** — pet owners register healthy pets as blood donors
4. **Urgent help board** — food donations, lost pets, injured strays, medical fundraising

See `CLAUDE.md` for full API reference.
# sapko-api
