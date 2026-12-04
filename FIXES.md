# Tournament 3.1 maintenance update

This archive is based on the user-supplied complete project ZIP, not an older edition.

- Preserves the existing numeric `Team.disqualified` type and checkbox conversion to 1/0; the admin request converts the value to boolean.
- Replaces the native round submission confirm dialog with an in-page confirmation to avoid unnecessary browser focus changes during proctoring.
- Cancels the confirmation when the crew/stage/screen/security state changes.
- Stops autosave for locked or disqualified crews, and waits for the queued draft save before submitting.
- Resynchronizes the fullscreen state when the monitoring effect changes and enables monitoring in individual mode as well as controlled mode.
- Hides question data after an individual timer expires.
- Uses the actual manual end time (if earlier than the original deadline) when finalizing drafts.
- Rejects login if an account was deleted or replaced between credential verification and session issuance.
- Keeps pinned Python dependencies, Vercel rewrite URL, assets, scoring, existing database schema and credentials configuration unchanged.

## Verification
- `pytest -q`: 18 passed (16 original tests plus two new regressions).
- Python compile check: passed.
- TypeScript transpile/syntax check: passed. This is NOT a full type check or production build.
- Full Vite build: blocked because this environment cannot resolve registry.npmjs.org and required packages are absent from npm cache.
- Live PostgreSQL, browser proctoring, and deployment are not verified by these checks.

## Install
Back up your existing project and extract the archive into its root, replacing matching files. Keep `.git`, `.env`, and `.venv`. Do not delete your live Supabase data. Do not deploy while an event is running.

PowerShell:
```
cd E:\Escape\DABS_Pirate_Adventure\frontend
npm ci
npm run build
cd ..
 git status
 git add backend/app.py frontend/src/main.tsx tests/test_game.py FIXES.md
 git commit -m "Fix tournament submission, expiry and session issues"
 git push origin main
```
Verify Render and Vercel deployment, /health, and demo gameplay including three-strike locking and organizer override. Export old results before any reset.
