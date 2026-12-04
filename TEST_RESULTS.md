# Local validation report

Date: 19 October 2026

## Passed

- 6 pytest tests of FastAPI server registration, API CSRF checks, sequential grading, full five-stage completion, per-team lock, persisted login, organizer login, penalty update, CSV download, stage timeout, and five-failed-unlock lockout.
- 28 simulated teams allocated 140 **distinct public-case fingerprints** in the SQLite database.
- Deterministic generator/validator tests over 250 seeded cases per stage (1,250 cases), plus an additional manual 600 seeds per stage (3,000 cases), checked correct answers grade 20/20 and missing answers grade 0/20.
- React TypeScript entrypoint syntax transpilation succeeded using locally available TypeScript compiler; 0 parse errors.
- Two 6-second motion-background WebM clips rendered successfully and integrated into React game scene.

## Not verified here

- Full React typecheck and Vite production bundle: `npm install` could not contact npm registry in this execution environment.
- Actual browser screenshot and responsiveness interaction tests, or participant mobile performance.
- Production Vercel deployment, production backend, managed PostgreSQL and multi-instance load testing.
- Real voice lip sync, advanced cutscene video, 75 distinct question templates, professional character sprite rigging.

Do not claim production readiness without these checks.
