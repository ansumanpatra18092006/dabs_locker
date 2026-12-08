# DABS Treasure Hunt 4.0
Mobile-first physical treasure hunt. Five checkpoints plus final destination. One question per checkpoint. Team-specific four-digit volunteer PINs (90-second validity, five wrong attempts before reissue), one secret five-digit treasure code per team. Server validates progression, and only reveals earned digits. Previous tournament tables are not modified or migrated. New hunt_* tables are initialized automatically. Use a backup before deployment.

## Local setup (PowerShell)
From project root:
```
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend/requirements.txt
$env:SECRET_KEY = 'replace-with-a-long-random-secret'
$env:ADMIN_PASSWORD = 'replace-with-a-strong-password'
cd backend
uvicorn app:app --port 8000
```
In another terminal, from project root:
```
cd frontend
npm ci
npm run dev
```
Open http://localhost:5173. For production, run npm run build before pushing. Existing Vercel rewrites, Render backend service, DATABASE_URL, SECRET_KEY, ADMIN_PASSWORD, and COOKIE_SECURE are retained. Set PRODUCTION=1 and COOKIE_SECURE=1 on HTTPS cloud hosting. Use the Supabase database owner connection with permission to create tables and enable RLS. No service keys in frontend. Render start command remains uvicorn app:app --host 0.0.0.0 --port $PORT (backend root). Existing frontend Vercel root stays frontend. Check /health returns version 4.0 and postgres in production.

## Event setup
1. Sign in using Admin tab and existing admin password. Configure six location names and clues (5 stations plus final destination). Default clues are placeholders, not actual campus locations.
2. Privately give each volunteer their station credential. They use Station tab, select station and sign in. Never disclose station credentials or admin export to teams.
3. Crews register (one phone per team, team name/password/language). Registration closes on event start; admin can reopen while event is running.
4. Start event, select a batch of crews, click Release selected. Global window is 180 minutes from Start; individual limit 15 minutes from release. To fit a three-hour total venue schedule, start after registration and manually end by the scheduled deadline. Target 10 minutes including travel; choose nearby locations and have participants walk.
5. Crew sees current location clue. Volunteer selects arriving crew, issues team-bound PIN and tells only that crew. PIN expires after 90s. Enter PIN to reveal question. Incorrect answer adds 15 seconds to adjusted finish time. Correct answer reveals digit and next clue. Repeat for 5 stations.
6. At final destination volunteer issues final PIN. Crew enters five collected digits. Server records finish time. Admin ranks finishers by adjusted completion time; non-finishers are ordered by stage count then name. Equal adjusted time is a tie (name is display order). Results remain private.
7. During questions, hidden-page events are monitored with three-second deduplication and third violation locks crew. Travel and final PIN entry are not monitored. Admin can unlock or clear. Monitoring is best-effort, can be bypassed, and queued reports are not durable across refresh/closure. Do not treat browser monitoring as proof of cheating. No GPS, camera, external AI or QR needed.
8. Export CSV before reset. Reset requires event ended and confirmation RESET; deletes only hunt teams/questions/logs, retains station settings. Rotate station credentials if needed.

## Tests and limits
Run `python tests/test_hunt.py` from root after installing backend dependencies and httpx. Local SQLite integration workflow passed; test uses isolated temporary database and synthetic answers. Python compilation and TypeScript transpilation checked. Full Vite build unavailable in authoring environment because npm packages could not be installed; run npm ci && npm run build on your machine. No live PostgreSQL/cloud/browser rehearsal performed. Question bank uses procedural families with unique canonical fingerprints, not 100 separately authored templates. Difficulty and 10-minute timing are estimates. Authentication endpoints need additional rate limiting for public hostile traffic; supervise event and restrict access as appropriate. Volunteer confirmation is human physical presence verification; PIN itself is not proof of location. No hard per-question timer; overall deadline enforced by server. Network required to submit; reload/login restores server progress. No member-name fields or separate manual queue adjustment in this version. Do not commit real .env or databases.
