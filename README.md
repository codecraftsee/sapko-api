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

To get an admin account, set `ADMIN_EMAIL` and `ADMIN_PASSWORD` (12+ characters) in `.env` before the first start: the API creates that user if it doesn't exist. Without them, no admin is created.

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

3. Check `https://api.sapko.rs/health`. The API refuses to start if `SECRET_KEY` is empty or the default.

To change any user's password on the server (it asks twice and shows nothing):

```bash
docker compose -f docker-compose.prod.yml exec api python -m app.scripts.set_password admin@sapko.rs
```

Tables are created on startup (`create_all`), which adds new tables but does not alter existing ones. A change to an existing column needs a manual migration.

### Deploys

Merging into `main` deploys automatically. The GitHub Actions workflow `.github/workflows/ci.yml` runs the tests on every pull request and push. After a push to `main` it also deploys the commit it just tested: it SSHes into the server, which runs `/usr/local/bin/sapko-deploy <commit>`.

The wrapper (`deploy/sapko-deploy`) checks that the commit is on `main`. If a newer commit is already live, it does nothing. Otherwise it runs that commit's `deploy/deploy.sh` as the systemd unit `sapko-deploy`, so the deploy finishes, or rolls back, even if the SSH connection drops. Its output is in `journalctl -u sapko-deploy`. `deploy.sh`:

1. checks out the commit and rebuilds the API. If `docker-compose.prod.yml` changed, it rebuilds every service whose config changed; if `deploy/Caddyfile` changed, it recreates Caddy;
2. waits up to 3 minutes for the API to be healthy;
3. **rolls back** to the previous commit if any of that fails (build, start or health), and the run fails on GitHub.

It refuses to deploy, and changes nothing, in three cases:

- An existing file in `app/models` changed. New model files (new tables) are fine. Apply the schema change by hand, then run `sapko-deploy <commit> --schema-applied` on the server.
- The server checkout has local changes.
- Another deploy is running.

To deploy again without a new commit, use "Run workflow" on the Actions tab. To deploy by hand on the server, run `sapko-deploy`, which deploys the newest `main`.

**Access.** The deploy key can run only `sapko-deploy`. It gets no shell and no forwarding, and over SSH it can pass nothing but a commit SHA. The secrets `DEPLOY_SSH_KEY`, `DEPLOY_HOST` and `DEPLOY_KNOWN_HOSTS` (the server's pinned host key) belong to the GitHub environment `production`, which only `main` may use, so pull request runs never get them.

**Trust.** The deploy runs as root, and so does code from `main`, through the Docker build. Anyone who can merge into `main` can therefore run code on the server, so protect `main` (required reviews). To revoke the key, delete its `github-actions-deploy@sapko-api` line from root's `~/.ssh/authorized_keys`.

## Features (MVP)

1. **Adoption listings** — dogs & cats available for adoption
2. **Urgent blood donor matching** — find compatible donors by blood group + location
3. **Donor registry** — pet owners register healthy pets as blood donors
4. **Urgent help board** — food donations, lost pets, injured strays, medical fundraising

See `CLAUDE.md` for full API reference.
# sapko-api
