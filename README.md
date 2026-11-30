# OrderFlow Sentinel

OrderFlow Sentinel is a local proof of concept for detecting, diagnosing, and safely resolving simulated order and API failures. It follows **INGEST → DETECT → DIAGNOSE → RESOLVE → VERIFY → LEARN** using deterministic rules; an optional Gemini key can enrich diagnosis wording, but is not required.

## Requirements

- Python 3.10+
- Node.js and npm

## Run locally

In PowerShell, start the API:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python run.py
```

The API listens on `http://localhost:8000`; interactive API documentation is at `http://localhost:8000/docs`. On first startup, it creates `backend/orderflow_sentinel.db` and seeds sample orders, incidents, service health, and recovery policies.

In a second terminal, start the web app:

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`. Vite proxies `/api` requests to the local API. No API key is needed for the demo. To enable optional Gemini explanation text, configure `GEMINI_API_KEY` in `backend/.env`; rule-based diagnosis remains the source of recovery decisions.

## Recommended demo

1. Open **Failure Lab** and create a demo order (already positioned at Payment).
2. Select **Payment Timeout (HTTP 504)** and inject it.
3. Review the deterministic diagnosis and linked evidence.
4. In **Resolution Center**, evaluate the policy, execute the safe payment-ledger reconciliation, and verify the business outcome. A payment retry is never attempted.
5. Inspect the resolved order and audit events.

For the guided walkthrough, select **Run Sentinel Demo** on the dashboard. Other useful scenarios in Failure Lab include inventory 503, missing warehouse event, invalid address, duplicate order, rate limiting, and the overdue/stalled-order scan. To exercise duplicate transaction detection, create an order with a transaction identifier in the simulator, then submit that same identifier again; the duplicate is blocked and linked to an incident.

## Tests and checks

```powershell
cd backend
python -m unittest discover -s tests -v
```

```powershell
cd frontend
npm run build
npm run lint
```

## Deploy a public demo (Vercel + Render)

This proof of concept has no authentication. Deploy it only as a public demo with synthetic data; do not enter real customer or order information. The API allows order creation, failure injection, recovery, and approval actions to unauthenticated callers. CORS only restricts browser origins and is not access control.

The backend needs a persistent disk to retain its SQLite database across restarts. The included Render blueprint requests a 1 GB disk on a disk-capable Starter service; review Render's current pricing before creating it. SQLite here is intended for a single-instance demo, not production traffic.

### 1. Deploy the API on Render

1. Sign in to Render and create a Blueprint from this GitHub repository (`vishxl-24/orderflow`); Render reads [render.yaml](./render.yaml).
2. Review the service and persistent disk plan/cost. The service root is `backend`; the build installs `backend/requirements.txt`, and the start command binds Uvicorn to Render's `$PORT`.
3. If the Vercel origin is not known yet, use `http://localhost:5173` for the initial `FRONTEND_ORIGINS` value. Replace it with the exact deployed Vercel origin (for example `https://orderflow-demo.vercel.app`, no trailing slash) after the frontend is created.
4. Wait for the Render service to become healthy. Record its origin, such as `https://orderflow-api.onrender.com`; check `https://<render-service>.onrender.com/health`.
5. Render sets `DATABASE_URL=sqlite:////var/data/orderflow_sentinel.db` and mounts the persistent disk at `/var/data`. Do not replace this with an ephemeral filesystem path if data must survive restarts.

### 2. Deploy the frontend on Vercel

1. Import `vishxl-24/orderflow` in Vercel and set the project **Root Directory** to `frontend`.
2. Use build command `npm run build` and output directory `dist`. [frontend/vercel.json](./frontend/vercel.json) provides the SPA fallback for BrowserRouter routes.
3. Add the build-time environment variable `VITE_API_BASE_URL` with value `https://<render-service>.onrender.com/api` (replace the hostname with the Render service origin). Apply it to the Production environment and to Preview only if you configure matching preview origins on Render.
4. Deploy and note the exact Vercel production origin. Add that origin to Render's `FRONTEND_ORIGINS` (comma-separated if multiple trusted origins), then redeploy/restart the API.
5. Redeploy the frontend after changing `VITE_API_BASE_URL`; Vite embeds `VITE_*` values in browser assets. Never store API keys or secrets in Vercel `VITE_*` variables.

### 3. Verify the deployment

- Open `https://<render-service>.onrender.com/health` and confirm it returns a healthy response.
- Open the Vercel site, refresh a deep route such as `/incidents`, and confirm it loads.
- Check the browser Network panel for successful calls to the Render `/api` endpoints and no CORS errors.
- Run the recommended payment 504 demo: create a demo order, inject the timeout, diagnose, evaluate, execute reconciliation, verify, then inspect the incident and audit history.
- Restart/redeploy the Render service and confirm an order remains in the SQLite database. Keep the disk attached; do not remove it during rollback.

### Environment variable reference

| Service | Variable | Value |
| --- | --- | --- |
| Render API | `DATABASE_URL` | `sqlite:////var/data/orderflow_sentinel.db` (provided by the blueprint) |
| Render API | `FRONTEND_ORIGINS` | Exact Vercel origin, e.g. `https://orderflow-demo.vercel.app` |
| Render API | `GEMINI_API_KEY` | Optional backend-only secret; omit for the rule-based demo |
| Vercel frontend | `VITE_API_BASE_URL` | `https://<render-service>.onrender.com/api` |

For local development, `DATABASE_URL` defaults to `sqlite:///./orderflow_sentinel.db`; the frontend's `VITE_API_BASE_URL` is unset and Vite keeps proxying `/api` to localhost. Local examples are in [backend/.env.example](./backend/.env.example).

## Scope and limitations

- All services, provider ledgers, retries, and event republishing are simulated; no real orders or payments are processed.
- SLA detection is an operator-triggered scan, not a continuously running scheduler.
- Diagnosis uses deterministic local rules. Gemini is optional wording enrichment and cannot authorize recovery.
- The POC does not include production authentication, role-based approval permissions, or external provider integrations. Public deployments are demos only and must not receive real customer data.
