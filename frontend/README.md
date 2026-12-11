# MCPRed — React workspace (v2)

Replacement frontend, built as a React 18 + Vite + Tailwind CSS application. The project scope Version 2.0 (section 12) specifies React / Next.js + Tailwind CSS. Vite is used as a local React build tool instead of adding a Next.js server or a second backend.

## Quick start on Windows

Node 22 LTS is recommended. Stop the old frontend if it is still running. In terminal 1:

```powershell
cd E:\MCPRed\backend
..\venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

In terminal 2:

```powershell
cd E:\MCPRed\frontend
npm ci
npm test
npm run build
npm run dev
```

Visit http://127.0.0.1:5174/ (not 5173). `strictPort` prevents Vite silently moving to another port. If the port is occupied, stop the specific old process or adjust the port in `vite.config.js`. The production-build preview (`npm run preview`) is also a local development server, on port 4174.

Set the server-side environment variable `MCPRED_API_ORIGIN` before starting Vite to select another backend origin. The default is loopback port 8000. The Vite proxy maps `/api/...` to FastAPI on port 8000. No backend changes or CORS changes are required. This application is intended for loopback-only development; it is not a production security boundary or a multi-user authenticated service. Do not expose the Vite server or unauthenticated API to public networks.

## Design

- Landing: black canvas, animated crimson ambient lighting, restrained radar/interface illustration, high-contrast typography, three honest capability descriptions and prominent workspace CTA.
- Workspace: quiet charcoal surfaces, compact tables, forms, JSON inspectors and a single accent color. No fabricated data, security score or vulnerability indicators. Layout responds to small displays; reduced-motion preferences disable animations.
- React components render API values as text, not raw HTML. Browser routes are hash based so direct reloads do not require custom backend routing. Record identifiers are checked for JavaScript's safe integer range before lookup. The workspace handles loading, errors, missing migrations and empty results. All data is from the existing local API.

## Available routes

- `#/` landing; `#/overview` and `#/workflow` scroll within the landing page.
- `#/app/projects` project CRUD; project detail and artifact registration, upload, assessment configuration/snapshot creation.
- `#/app/discovery` controlled fixture enumeration, discovery history, schema inspector and scope information.
- `#/app/generation` stored synthetic generation observations, reports, events, candidates and fingerprints. Read-only; no generation trigger added.
- `#/app/system` local backend and storage availability; explicit migration guidance.

Module 3 storage is not auto-installed. A 503 migration-required response is displayed rather than bypassed or hidden. See `docs/generation-persistence.md` and `docs/generation-storage-integrity.md` in the repository. Uploaded artifacts are not executed. Runtime findings, adaptive scheduling and OECS are outside this milestone.

## Verification and remaining checks

Run `npm test` for the API client and pagination regressions, and `npm run build` for production assets.

Manual smoke checklist:

1. Landing page loads with no console errors; links navigate/scroll correctly; enable reduced motion and check animation stops.
2. Enter workspace; verify actual projects load, empty states work, and API status reflects the backend. Create/edit a disposable project. Delete only that test project if unused.
3. Inspect a registered artifact, configuration, assessment snapshot, and an existing discovery result. For fixture-only enumeration use the existing controlled fixture action.
4. Inspect existing generation history (or explicit storage-unavailable response), candidate JSON and pagination. No fake records are rendered.
5. Stop backend and refresh; verify a readable error. Restore backend and retry. Test at narrow viewport widths and keyboard navigation.
6. Run existing backend regression suite from repo root after the UI smoke test; note manual create/update operations intentionally write to the configured database. Prefer a disposable database for manual write testing.

The frontend does not modify backend source. Keep the old frontend until v2 is verified; remove it in a separate reviewed commit if desired.
