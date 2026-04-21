# Docker Quick Start

## 1. Configure environment
Copy and edit env vars:
```bash
cp .env.example .env
# edit SECRET_KEY, RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET
```
(`DATABASE_URL` is overridden by docker-compose to point to the Postgres service.)

## 2. Build & run
```bash
docker compose up --build
```
App: http://localhost:5000

## 3. Run database migrations (first time)
In a second terminal:
```bash
docker compose exec web flask db init      # only first time, if migrations/ missing
docker compose exec web flask db migrate -m "init"
docker compose exec web flask db upgrade
```

## 4. Stop / clean
```bash
docker compose down            # stop
docker compose down -v         # stop + delete db & uploads volumes
```

## Production notes
- Set strong `SECRET_KEY` and real Razorpay live keys in `.env`.
- Put a reverse proxy (Nginx / Caddy / Traefik) in front for HTTPS.
- Back up the `pgdata` and `uploads` volumes regularly.

## Create an admin user

After the app is running and the DB schema is up:

```bash
# Docker
docker compose exec web flask create-admin admin@metro.in StrongPass123 --name "Super Admin"

# Local
flask create-admin admin@metro.in StrongPass123 --name "Super Admin"
```

Login with that email — you'll be redirected to `/admin` where you can view, search and filter all applications.

> ⚠ Schema change note: this version adds an `is_admin` column to the `user` table.
> Run `flask db migrate -m "add is_admin"` then `flask db upgrade`, or for SQLite dev just delete the old `metro.db` and let `db.create_all()` recreate it.
