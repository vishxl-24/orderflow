# OrderFlow Sentinel

OrderFlow Sentinel is a proof of concept for detecting, diagnosing, and safely resolving order and API failures. It follows **INGEST → DETECT → DIAGNOSE → RESOLVE → VERIFY → LEARN**.

The application uses a React/TypeScript frontend and a FastAPI/SQLAlchemy backend with SQLite by default. Diagnosis and recovery decisions use deterministic rules. Gemini is optional and may enrich diagnosis wording; it does not authorize recovery.

> **Demo only:** orders, provider responses, retries, reservations, and event publishing are simulated. Do not enter real customer or payment data. There are no production service integrations or user authentication.

## Run locally

Requirements: Python 3.10+, Node.js, and npm.

Start the backend in one PowerShell terminal:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python run.py
```

Start the frontend in another terminal:

```powershell
cd frontend
npm install
npm run dev
```

Open the Vite URL shown in the frontend terminal, normally `http://localhost:5173`. The API listens on `http://localhost:8000`; its interactive documentation is at `http://localhost:8000/docs`.

The backend creates `backend/orderflow_sentinel.db` and seeds sample data on first startup. Optional Gemini diagnosis wording enrichment reads `GEMINI_API_KEY` from `backend/.env`. Copy `backend/.env.example` to `backend/.env` and set the key locally; `.env` is ignored by Git. Without a key or when Gemini is unavailable, diagnosis continues using the deterministic rule engine. Gemini only rewrites the explanation: diagnosis fields, recovery policy, and authorization remain rule-based.

## Demo workflow

1. In the Dashboard, open **Guided Demo** and select a payment-ledger observation. **Unknown** is the safe default; choose **Confirmed** only to demonstrate verified recovery.
2. Start the demo. It creates a persisted order, injects a payment timeout through Failure Lab, diagnoses the incident, evaluates policy, records the selected synthetic ledger observation, executes the permitted recovery, verifies the business state, and writes an audit record.
3. Follow the live steps, IDs, timestamps, evidence, and before/after order snapshots. The final result is independently shown as `VERIFIED`, `UNKNOWN`, `FAILED`, or `ESCALATED`.
4. Choose **Reset display** to run again. Reset only clears the guided-demo display state; it does not delete the persisted order or audit history.
5. To explore other cases, use **Failure Lab** to select an eligible order and scenario, review its context, advance the order through normal processing if needed, and explicitly inject the failure. Injection automatically persists diagnosis and evaluates policy; eligible recovery actions run through the backend workflow.
6. When the simulator requires business/provider evidence, record the applicable synthetic observation. The backend then continues eligible execution and verification. An executor/API success or an incident status of `resolved` alone is not proof of recovery.
7. If policy requires a person or evidence is inconclusive, use **Investigation Queue** to assign and investigate the case. Record findings before re-evaluating policy; investigation does not authorize an unsafe action.
8. Review the order event timeline, before/after recovery evidence, and audit history.

The available Failure Lab scenarios cover payment timeout (504), inventory unavailable (503), missing warehouse event, SLA breach, invalid address (422), rate limit (429), duplicate order, stalled order, and unknown API failure. The overdue/stalled scan is operator-triggered.

## Safety behavior

- Payment timeouts are reconciled before any retry; the demo must not blindly charge again.
- Inventory retries are bounded. Recovery should only be reported when reservation evidence exists.
- Warehouse history is checked before event republishing.
- Customer address data is not automatically changed.
- Duplicate transaction identifiers are blocked from creating a second order.
- Duplicate-order incidents are resolved automatically only after persisted evidence confirms that the original order is still the sole order for its transaction identifier.
- SLA scans automatically evaluate safe recovery eligibility. A stage advances only when persisted event history and service-health evidence permit one normal transition; otherwise an investigation task records why it was not safe.
- SLA, unknown, and ambiguous outcomes are escalated or left on hold rather than marked recovered.
- Approval, investigation, recovery, and verification decisions are written to the audit trail.
- Provider observations entered for demos are explicitly marked as synthetic operator-recorded evidence; they are not responses from a live provider.

## Known limitations

- Provider calls, payment reconciliation, inventory retries/reservations, and event publishing are simulated.
- The guided demo and resolution actions use simulated integrations. A `VERIFIED` result means the explicitly recorded synthetic evidence met the configured business condition; it does not attest to an external provider.
- Automatic recovery coverage is limited to existing simulator actions. The project does not yet implement alternate-warehouse inventory routing, broadband serviceability normalization, or a persisted external network-activation workflow. No 95–97% recovery rate is claimed.
- SLA scanning is manual; no background scheduler is configured.
- The application has no login or role-based access control.

## Checks

Backend tests:

```powershell
cd backend
python -m unittest discover -s tests -v
```

Frontend production build:

```powershell
cd frontend
npm run build
```

## Main API routes

- `GET /api/orders` and `GET /api/orders/{id}/timeline`
- `GET /api/incidents` and `POST /api/incidents/{id}/diagnose`
- `GET /api/simulation/scenarios`
- `POST /api/simulation/inject-failure`
- `POST /api/simulation/incidents/{id}/business-outcome`
- `POST /api/simulation/detect-sla`
- `POST /api/simulation/run-demo` and `GET /api/simulation/demo-status`
- `POST /api/recovery/evaluate/{id}`, `/execute/{id}`, and `/verify/{id}`
- `GET /api/investigations` and `POST /api/investigations/{task_id}/assign`, `/start`, and `/complete`
- `GET /api/audit`
- `GET /api/dashboard/metrics`

See `/docs` for request and response schemas.
