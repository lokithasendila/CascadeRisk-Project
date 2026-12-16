# Shared database (PostGIS in Docker)

## 1. Install Docker Desktop (once)
- Mac: docker.com/products/docker-desktop. Choose "Apple silicon" (M1–M4) or "Intel chip".
  Apple silicon: Docker Desktop → Settings → General → turn on "Use Rosetta…" → Apply & restart.
- Windows: same page, "Docker Desktop for Windows". Accept the WSL 2 option when asked, restart the PC.
- Open Docker Desktop and wait until it says Docker is running.
- Check: `docker --version` and `docker compose version`

## 2. Get the project
```bash
git checkout dev
git pull
```

## 3. Create your .env (never commit it)
Mac/Git Bash: `cp .env.example .env`   ·   Windows PowerShell: `copy .env.example .env`
Open .env and put the same password in POSTGRES_PASSWORD and inside DATABASE_URL.
Use only letters and numbers in the password.

## 4. Start the database
```bash
docker compose up -d
docker exec -it cascaderisk-db psql -U cascaderisk -d cascaderisk -c "\dt"
```
You should see the tables (stations, …).

## Every day
Start: `docker compose up -d`   ·   Stop: `docker compose stop`

## When someone adds a new table file (db/init/0X_….sql)
After `git pull`, apply it once (no data is lost):
```bash
docker exec -i cascaderisk-db psql -U cascaderisk -d cascaderisk < db/init/0X_file.sql
```
(Windows PowerShell: `Get-Content db/init/0X_file.sql | docker exec -i cascaderisk-db psql -U cascaderisk -d cascaderisk`)

## Adding your own tables
- C1 → db/init/01_c1.sql · C2 → 02_c2.sql · C3 → 03_c3.sql · C4 → 04_c4.sql
- Edit only your own file. Use CREATE TABLE IF NOT EXISTS. Link stations by station_id.
- Follow the agreed table design (columns, Sri Lanka time, EPSG:4326, metres/mm).

## Problems
- "Cannot connect to the Docker daemon" → open Docker Desktop.
- "port 5433 is already allocated" → another PostgreSQL is running; stop it, or change the port to "5433:5432" in docker-compose.yml and localhost:5433 in .env.
- Tables missing → `docker compose down -v` then `docker compose up -d` (this deletes local data).