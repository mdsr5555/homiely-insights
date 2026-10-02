# Homiely Insights

Private stock and reorder dashboard for Homiely's Amazon UK and FR listings.
See [PLAN.md](PLAN.md) for the full brief and [CHANGELOG.md](CHANGELOG.md) for progress.

Everything runs in Docker, so you only need **Docker Desktop** installed and running.

## First-time setup (local)

1. Copy the settings template and fill it in:
   ```
   copy .env.example .env
   ```
   Open `.env` and set at least `POSTGRES_PASSWORD` (any long random text) and the three
   `SP_...` Amazon values. `.env` holds secrets and is never committed.

2. Build and start everything (database, web app, worker):
   ```
   docker compose up -d --build
   ```

3. Create the database tables:
   ```
   docker compose exec web alembic upgrade head
   ```

4. Create your login (it asks for the password twice):
   ```
   docker compose exec web python -m scripts.create_user you@example.com
   ```

## Everyday commands

| What | Command |
|---|---|
| Is the web app alive? | open http://localhost:8000/health |
| Watch the worker's log | `docker compose logs -f worker` |
| Run an inventory sync now | `docker compose exec worker python -m worker.jobs sync_inventory` |
| See recent syncs | `docker compose exec db psql -U homiely -d insights -c "select job, started_at, status, rows, error from sync_runs order by id desc limit 5"` |
| Count SKUs and snapshots | `docker compose exec db psql -U homiely -d insights -c "select (select count(*) from skus) skus, (select count(*) from inventory_snapshots) snapshots"` |
| Run the tests | `docker compose run --rm web pytest` |
| Stop everything | `docker compose down` (your data is kept) |
