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

## Scope and limitations

- All services, provider ledgers, retries, and event republishing are simulated; no real orders or payments are processed.
- SLA detection is an operator-triggered scan, not a continuously running scheduler.
- Diagnosis uses deterministic local rules. Gemini is optional wording enrichment and cannot authorize recovery.
- The POC does not include production authentication, role-based approval permissions, or external provider integrations.
