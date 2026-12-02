# Deferred Checks (Requires Docker)

These checks are deferred while working in **no-Docker mode (Phases 1–3)**. Run them once Docker Desktop is installed before beginning Phase 4.

## Phase 1 (`foundation`)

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

## Phase 2 (`asset_library`)

1. **Containerized asset library endpoints and media serving**
   ```powershell
   docker compose up -d --build backend
   curl.exe -sS http://localhost:8000/characters
   curl.exe -sS http://localhost:8000/backgrounds
   curl.exe -sS -I http://localhost:8000/media/assets/characters/ramu/poses/standing.png
   ```
   Expected: `backend` container loads `assets/` cleanly at startup; `/characters` and `/backgrounds` return relative `/media/assets/...` URLs; `/media/assets/...` returns `200 OK` with `image/png`.
