# Escape from DABS Data Locker — The Cursed Data Treasure

A fully-online, pirate-themed, five-stage case-study game for second-year students.

## Implemented

- React + TypeScript/Vite participant experience with original generated art, layered animated scenes, cinematic dialogue, interactive treasure map, case-study evidence panels, four-part problems per scene, key-award overlay, final chest and scoreboard.
- Python FastAPI server with persistent SQLite storage, PBKDF2 crew passwords, signed cookie sessions, CSRF tokens, server-enforced 40-minute timer, one-shot submissions, five team-specific secrets, admin login/audit/penalties/disqualification/CSV export, and near-live polling leaderboard.
- Five parameterized scenario families: Python cargo tracing, statistics outlier audit, debugging cargo controllers, business profit analysis, and four-door logic deduction. Team allocations have unique fingerprints with SQLite UNIQUE constraint, created transactionally at signup. All grading and full cases are kept on the server.
- Responsive layout, reduced-motion accessibility, optional UI sounds.

## Running locally

**Terminal 1 — backend** (Python 3.10+)

```bash
cd backend
python -m pip install -r requirements.txt
export SECRET_KEY="replace-with-a-long-random-secret" # PowerShell: $env:SECRET_KEY="..."
export ADMIN_PASSWORD="choose-a-strong-organizer-password"
python -m uvicorn app:app --reload --port 8000
```

**Terminal 2 — frontend** (Node 20+)

```bash
cd frontend
npm install
npm run dev
```

Visit http://localhost:5173 . Sign up with a crew name and password (minimum 8 characters). The React dev server proxies `/api` to FastAPI. For a one-server demo, run `npm run build`, then start FastAPI and visit port 8000, because the backend serves the built frontend if `frontend/dist` exists.

## Automated checks

```bash
python -m pytest tests -q
cd frontend && npm run build
```

## Online deployment guidance

- Frontend: Vercel, root directory `frontend`, Vite framework, build `npm run build`, output `dist`. Set up an HTTPS-reachable backend API or a Vercel rewrite forwarding `/api/*` to it. A backend URL must be connected before participant authentication and scoring will work.
- Backend: Render/Railway/VPS hosting persistent Python ASGI app (`uvicorn app:app --host 0.0.0.0 --port $PORT` run within backend directory), `SECRET_KEY` and `ADMIN_PASSWORD` set, `COOKIE_SECURE=1`, persistent volume for `DATABASE_PATH` when using SQLite. For public-scale events, use PostgreSQL and a shared rate-limit store; the bundled SQLite app is a one-instance prototype.
- The integrated same-origin FastAPI build is the easiest functional first deployment. **Do not publish a contest without HTTPS, secrets, a managed persistent database, load testing, and security review.**
- Avoid Vercel Hobby for commercial or ineligible organizational production usage; confirm plan eligibility and traffic quota before public event.

## Visual assets and free media

Original AI-generated game concept artwork is included in `frontend/public/assets/` with cropped optimized atmosphere layers. Background atmosphere, ship-like movement, fog, twinkle and key effects are code-driven and require no paid video-generation credits. No paid Runway/Higgsfield/HeyGen jobs were submitted. There are no generated talking-avatar videos in this edition, and the captain's dialogue is text/typewriter, not synchronized speech. The art is a concept-game UI illustration rather than six independent character sprites; individual playable cutscenes and genuine video loops remain future polish.

## Question engine & uniqueness

`backend/challenges.py` has private scenario constructors and deterministic graders. A secure random seed varies data for each team; registration allocates five cases in one transaction; the database rejects duplicate **visible stage-case** fingerprints. This guarantees different case instances at the stage level, not that different teams will never encounter the same underlying question *type* or algebraic structure. Difficulty is reasonably aligned by four objective sub-questions at 5 marks each, but was not psychometrically calibrated. The current project contains five rich generative templates, **not** the 75 independent templates proposed in the aspirational master prompt.

## Known limitations

- Frontend dependencies need to be fetched via `npm install` on a network-connected device. The build has not been verified in network-restricted environments.
- Only single-process/local rate safeguards. Unlock checks allow five wrong attempts per crew, but an additional robust IP-based rate limiter and CAPTCHA are required before a public event.
- SQLite is unsuitable for horizontally scaled traffic without adapting data access to PostgreSQL.
- No billing-based AI-video features, no fully live WebSocket leaderboard, no real-time shared teammate editing. The team captain uses one crew account.
- Admin editing supports penalty/disqualification and export; editing scenario templates, time windows, and audit viewing through UI are not included.
- No production deployment is implied by this zip; set up database and backend before deploying the Vercel frontend.
