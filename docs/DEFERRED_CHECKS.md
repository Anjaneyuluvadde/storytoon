# Deferred Checks (`NOT VERIFIED`)

All Docker checks and real Postgres (Supabase) checks below remain **NOT VERIFIED** while developing locally with `DATABASE_URL=sqlite:///./storage/dev.db` and without Docker, Redis, or Celery (Phases 1–8).

## Supabase / Real Postgres Checks (`NOT VERIFIED`)

Run before switching production / final verification to Supabase Postgres:

1. **Migrations via Direct or Session Pooler Connection (`sslmode=require`)**
   - Set `DATABASE_URL` to the Supabase **direct** or **session pooler** URL with `sslmode=require` (do not run DDL migrations through the transaction pooler):
     ```text
     postgresql+psycopg://postgres.<project-ref>:<password>@<host>:5432/postgres?sslmode=require
     ```
   - Run:
     ```powershell
     cd backend
     .\.venv\Scripts\python.exe -m alembic upgrade head
     ```
   - Expected: all migrations apply cleanly against Postgres without SQLite-only assumptions.

2. **Transaction Pooler Prepared-Statement Setting**
   - If the runtime application uses Supabase's **transaction pooler** (port `6543` / PgBouncer transaction mode), disable psycopg server-side prepared statements (`prepare_threshold=None` in `connect_args` / connection options).

3. **Full Test Suite Against Real Postgres**
   - Point test `DATABASE_URL` at a dedicated Supabase/Postgres test database with `sslmode=require` and run:
     ```powershell
     cd backend
     .\.venv\Scripts\python.exe -m pytest -v
     ```
   - Expected: all tests pass cleanly against real Postgres.

4. **Supabase Security Hardening**
   - **Enable Row Level Security (RLS) on all tables** in Supabase (`ALTER TABLE ... ENABLE ROW LEVEL SECURITY;`).
   - **Use no `anon` key** in the backend or frontend; StoryToon accesses Postgres strictly from the backend via `DATABASE_URL` (server-side role), never via browser PostgREST.

---

## Docker Checks (`NOT VERIFIED`)

### Phase 1 (`foundation`)

1. **Docker Compose stack startup (`postgres`, `redis`, `backend`)**
   ```powershell
   Copy-Item .env.example .env -ErrorAction SilentlyContinue
   docker compose up -d --build
   docker compose ps
   ```
   Expected: `postgres` and `redis` report `healthy`; `backend` is `running` on port `8000`.

2. **Containerized backend health check (with Postgres and Redis reachable)**
   ```powershell
   curl.exe -sS http://localhost:8000/health
   ```
   Expected: `{"app":"ok","database":"ok","redis":"ok"}`.

3. **Postgres & Redis connectivity from containers**
   ```powershell
   docker compose exec postgres pg_isready -U storytoon -d storytoon
   docker compose exec redis redis-cli ping
   ```
   Expected: `accepting connections` and `PONG`.

4. **Teardown**
   ```powershell
   docker compose down
   ```

### Phase 2 (`asset_library`)

1. **Containerized asset library endpoints and media serving**
   ```powershell
   docker compose up -d --build backend
   curl.exe -sS http://localhost:8000/characters
   curl.exe -sS http://localhost:8000/backgrounds
   curl.exe -sS -I http://localhost:8000/media/assets/characters/ramu/poses/standing.png
   ```
   Expected: `backend` container loads `assets/` cleanly at startup; `/characters` and `/backgrounds` return relative `/media/assets/...` URLs; `/media/assets/...` returns `200 OK` with `image/png`.
