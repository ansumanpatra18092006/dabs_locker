# DABS Pirate Adventure — Organizer + Supabase edition

The original five-stage game, pirate artwork, unique case engine, crew authentication and final vault remain. This edition adds a private live organizer dashboard, persistent Supabase PostgreSQL support, a synchronized event clock, registration controls and controlled publication of rankings.

## Start locally (Windows PowerShell)

From the root of the extracted project:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r backend/requirements.txt
$env:SECRET_KEY = (python -c "import secrets; print(secrets.token_hex(32))")
$env:ADMIN_PASSWORD = 'replace-with-a-long-private-password'
$env:COOKIE_SECURE = '0'
$env:EVENT_CONTROLLED = '1'
$env:SHOW_TEAM_SCORES = '0'
$env:EVENT_MINUTES = '40'
Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
Remove-Item Env:PRODUCTION -ErrorAction SilentlyContinue
cd backend
python -m uvicorn app:app --reload --port 8000
```

In another terminal, from the project root:

```powershell
cd frontend
npm ci
npm run dev
```

Visit http://localhost:5173. Open Organizer, enter the configured password. Register crews from a separate browser/private window. The backend uses a fresh local SQLite file if no DATABASE_URL is supplied. `.env.example` is documentation; this app does not automatically load `.env` files. To run with an individual timer for local experimentation, set EVENT_CONTROLLED=0 before starting the backend.

## Deploy to Supabase + Render + Vercel

### 1. Supabase PostgreSQL

1. Create a dedicated project at https://supabase.com/dashboard. Prefer a region near the backend, if available. Use a strong database password.
2. Open **Connect → Session pooler**. Copy the PostgreSQL URI (port 5432). This is the database connection string, not the public Supabase URL, anon key, or service-role API key.
3. Replace the password placeholder with the URL-encoded database password. Example (not a real credential):

   `postgresql://postgres.PROJECT_REF:PASSWORD@POOLER_HOST:5432/postgres?sslmode=require`

4. Save it only in Render's secret environment variables. Do not paste it into a frontend file or GitHub.
5. No manual CREATE TABLE SQL is required. On startup the backend creates teams, allocations, submissions, audit and event_settings. It enables RLS and revokes public/anon/authenticated access to these tables. It uses the database owner's connection via the backend, not the Supabase public REST API. Use a new dedicated project to avoid conflicting table names or policies.

This is a fresh event database. The bundled local rehearsal database was deliberately not copied. Existing production/team records are not automatically migrated. If you need to preserve an earlier database, back it up and migrate separately before switching. Do not switch database or event modes mid-event.

### 2. Render

Push the entire project root into your existing private GitHub repository. Do not commit `.env`, SQLite database files, `.venv`, node_modules or dist. Keep question-generation and grading code private.

Create a Python Web Service at https://dashboard.render.com or update your existing service:

| Setting | Value |
|---|---|
| Root directory | `backend` |
| Build command | `pip install -r requirements.txt` |
| Start command | `uvicorn app:app --host 0.0.0.0 --port $PORT` |
| Health check | `/health` |

Configure environment variables:

| Key | Value |
|---|---|
| DATABASE_URL | Supabase Session pooler URI from step 1 |
| SECRET_KEY | One permanent random secret, e.g. `python -c "import secrets; print(secrets.token_hex(32))"` |
| ADMIN_PASSWORD | Strong, private organizer password |
| COOKIE_SECURE | `1` |
| PRODUCTION | `1` |
| EVENT_CONTROLLED | `1` |
| EVENT_MINUTES | `40` (initial duration for a fresh DB) |
| SHOW_TEAM_SCORES | `0` (students cannot see even their own marks) |

Do not set DATABASE_PATH in cloud hosting. Production refuses to start without DATABASE_URL, SECRET_KEY and ADMIN_PASSWORD, so it cannot silently fall back to SQLite. The backend uses up to 8 pooled connections per process; keep one Uvicorn worker for this event until tested. Do not change SECRET_KEY during competition. The duration is persisted and can be changed from Organizer before the event starts.

Once deployed, visit `https://YOUR-SERVICE.onrender.com/health`. It should respond with status ok and database postgresql. Inspect Supabase Table Editor for the new tables. If startup fails, inspect Render logs for connection/authentication errors. Free Render service can sleep; Supabase data is independent of its filesystem. Wake the backend and verify health before the event. Use a paid always-on instance if the live rehearsal shows cold-start or performance problems.

### 3. Vercel

In `frontend`, copy `vercel.json.example` to `vercel.json`, replacing both `https://YOUR-RENDER-SERVICE.onrender.com` placeholders with the actual Render hostname. Commit and push that file.

Import the same GitHub repository at https://vercel.com/new. Choose root directory `frontend`, framework Vite, install command `npm ci`, build command `npm run build`, output directory `dist`. The Vercel rewrites keep API requests same-origin, which is important for session cookies and CSV export. Do not set the Supabase database URL in Vercel. Confirm plan eligibility and quotas for your event.

## Organizer workflow

1. Open the deployed site, choose Organizer, and sign in. In a separate browser/private window, register a crew.
2. Set the event duration before starting. Keep registration open until all crews have joined. The waiting lobby reveals no questions.
3. Choose **START ALL CREWS** once. This closes registration and starts one synchronized timer for all teams. Student pages poll every ten seconds; they may refresh to see the new state immediately.
4. The Organizer dashboard refreshes roughly every five seconds. It displays rank, raw/net marks, penalties, stage marks, remaining time, completion time, vault status, search, sorting, and filtering. Scores are server-side and survive Render restarts with Supabase.
5. Apply penalties/disqualifications if needed. Export CSV during or after the event. Rankings use nonnegative net marks, then completion time of the fifth stage, then creation order and ID; disqualified teams are excluded from rankings.
6. The deadline automatically stops submissions and vault unlocks. Alternatively choose **END COMPETITION**. Then choose **PUBLISH FINAL RESULTS** only when ready to reveal scores. Use Hall of Fame fullscreen for projection. Before publication, only the organizer can access rankings. The team-specific score setting is configured through SHOW_TEAM_SCORES; changing it requires restarting the backend.
7. Export a final CSV and keep it safely. For another event use a fresh dedicated database; no destructive reset button is included.

## Tests and readiness

```powershell
python -m pip install -r backend/requirements-dev.txt
# From the root, unset DATABASE_URL and PRODUCTION for isolated local tests.
python -m pytest tests -q
python tests/load_test.py 100
cd frontend
npm ci
npm run build
```

`load_test.py` is a local in-process ASGI rehearsal using a temporary SQLite database, not a real network or cloud benchmark. It intentionally refuses a configured DATABASE_URL. Do not run the tests against live event data. Full cloud verification requires your Supabase credentials and deployment. Check that two or more devices can register, that the common start is synchronized, that rankings are blocked for students before publication, and that scores persist after restarting Render. Rehearse with at least 100 concurrent teams on an isolated deployment before the real event.

Remaining limitations: no distributed login rate limiter/CAPTCHA, no password recovery or destructive reset, no shared teammate editing, no multi-event history UI, no calibrated equal-difficulty guarantee. Browser rendering, full frontend production build and PostgreSQL runtime behavior were not verified in the editing environment due to unavailable dependencies and no cloud database credentials. The actual hosting capacity depends on plan, network, database latency and usage. Free service availability is not guaranteed.

Official setup references: https://supabase.com/docs/guides/database/connecting-to-postgres and https://render.com/docs/free.
