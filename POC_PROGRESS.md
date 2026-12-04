# POC Progress

## Completed

- Preserved the React/TypeScript, FastAPI, SQLAlchemy, and SQLite architecture, existing order workflow, approvals, audit trail, and dashboard charts. The old nine-scenario API remains for compatibility, but is no longer rendered on the active `/failure-lab` route.
- Replaced the active Failure Lab UI with exactly six broadband scenario cards. Each has a separate preview action and `TRIGGER FAILURE` button; previews show service/dept, failure/error, stage, business impact, diagnosis, recovery policy, and verification condition.
- Added a prominent execution panel with the seven-stage order pipeline, persisted order/incident IDs, timestamped event playback, diagnosis and evidence, recovery policy/result, before/after snapshots, verification result, and audit history. Auto Run, Run Next Step, Pause, and Reset Demo control the visible playback; reset retains persisted records.
- Failure Lab evidence is now projected per scenario and stage into separate diagnostic and recovery rows. Timeline evidence is allowlisted by processing stage; unrelated customer/order fields and raw ORM/audit metadata are omitted from this UI response while persisted audit records remain intact.
- Added a reusable structured evidence-row component for the Failure Lab and Operations diagnosis/recovery views. Before/after snapshots show only business state and relevant payment, inventory, and warehouse details; duplicate customer references are masked.
- Added `/api/simulation/broadband/run`, which creates a demo order, advances through the normal order workflow, injects a persisted failure, and reuses diagnosis, recovery policy, execution, and independent verification. Six scenarios are covered: payment timeout, alternate-warehouse router stock, duplicate submission, provisioning, missing dispatch event, and customer-address correction.
- Broadband payment defaults to an explicit simulated CAPTURED ledger response; not-found and unknown responses are selectable. Unknown payment verification records no charge retry and puts the order on hold. The original HTTP 504 remains in the event timeline.
- Broadband address correction records a request only, leaves the submitted address unchanged, and keeps the order on hold for customer input; generic address incidents retain their existing approval workflow.
- SLA scans identify overdue or stalled orders and reuse unresolved incidents. Any order transition is made only by the policy-controlled recovery workflow after evidence checks.
- Recovery evaluation persists the before-order snapshot, incident context, policy decision, and expected business condition in the existing recovery-action metadata.
- Execution persists the executor result and after-execution order snapshot. Verification independently checks persisted business observations plus order state; executor success and an incident's `resolved` status alone cannot produce `VERIFIED`.
- Verification results (`VERIFIED`, `FAILED`, `PENDING`, `ESCALATED`, `UNKNOWN`), timestamps, evidence, and before/after snapshots are stored in the recovery action and audit history.
- Payment recovery requires an explicit ledger observation and never retries a payment blindly. Unknown/not-found outcomes keep the order on hold and escalate safely.
- Inventory, warehouse, and rate-limit recovery require independent persisted evidence; inventory quantity, warehouse processing, Retry-After, and retry limits are checked before advancing an order.
- Resolution Center offers explicit operator-entered synthetic observations and a before/after evidence view. UI and API distinguish these observations from live integrations.
- Dashboard business KPIs are calculated from persisted incidents/actions/verification metadata: active/total incidents, automatically verified recoveries, autonomous recovery percentage, human-intervention cases, recovery failures, pending verification, average detection/recovery time, SLA breaches, duplicate charges prevented, and customer notifications.
- Guided Dashboard demo calls the normal order creation, failure injection, diagnosis, policy, recovery, verification, and audit workflows. It exposes actual IDs, timestamps, evidence, snapshots, and final result. Unknown is the default observation; reset clears only the in-memory display state and permits another run.
- Risk-aware routing separates diagnosis risk from recovery-action risk. Safe, eligible order-delay recovery uses one normal order-processing transition; sensitive actions require approval; uncertain/escalated/failed cases enter a durable investigation queue.
- Investigation tasks support assignment, investigation, findings, audit history, and policy re-evaluation. Legacy escalated/failed incidents are backfilled into the queue when it is loaded.
- A normal-stage transition failure is persisted with the failed execution result, after-state, and recovery audit event.
- Dashboard automation and human-intervention figures are derived from persisted recovery actions, approvals, investigations, incidents, and verified outcomes. It shows a human-intervention case count, not the previously removed human-intervention rate. Synthetic workflow data is not represented as a live integration.
- Approval cards keep reviewer assignment state per approval and distinguish assignment from completed review.
- Failure injection now runs the existing persisted diagnosis and recovery-policy workflow automatically. Actions permitted by policy execute without a separate diagnosis/evaluate click; business verification still requires independent persisted evidence.
- Recording a simulated provider/business observation automatically resumes eligible execution and verification. Unknown, failed, or investigation-required incidents remain held/routed safely.
- SLA scans automatically diagnose and evaluate detected cases. A breach can advance one normal stage only when stage history, incident state, and current/next service health prove it safe; otherwise the investigation task records the blocker.
- Duplicate transaction submissions retain the original order, persist the duplicate-block event, and automatically resolve only when database evidence confirms the idempotency key still maps to exactly one order. The original order is not put on hold.
- Updated project-only README, browser title, and favicon.
- Optional Gemini explanation enrichment uses the backend-only Interactions API with stateless requests. It enriches explanation text only; deterministic diagnosis fields and recovery policy remain authoritative. Credentials load from the explicit `backend/.env` path, and missing keys or API failures use the deterministic explanation.
- `.env.example` contains an empty key placeholder, and `backend/.gitignore` already excludes `.env`. The deprecated `google-generativeai` dependency was removed; Gemini calls use the existing `requests` dependency and keep the key in an HTTP header.
- Application timestamps use aware UTC values in Python, legacy database-naive values are interpreted as UTC, and APIs serialize ISO timestamps with an explicit UTC offset. Frontend date parsing treats legacy timezone-less values as UTC and formats all displayed timestamps consistently in the viewer's local timezone.

## Bugs fixed

- Removed the verification shortcut that trusted an already-resolved incident; an incident previously marked resolved without durable VERIFIED evidence is reopened for investigation.
- Removed fabricated default payment confirmation from recovery context; absent ledger evidence is now unknown.
- Removed the guided demo's hand-written success path that bypassed normal services.
- Prevented API/executor success from advancing orders without the required independent business condition.
- Fixed `order_delay` routing so a safe, policy-approved normal stage transition is not mislabeled as SLA escalation. Ineligible cases are explicitly routed to investigation rather than left without an actionable work item.
- Rejected approvals now remain unresolved, preserve the customer address, and route into the audited investigation queue.
- Fixed Failure Lab injection to kick off backend diagnosis and policy evaluation rather than presenting a new incident as awaiting manual diagnosis.
- Fixed SLA and order-delay detection to enter the same backend recovery workflow automatically, avoiding escalation when a narrowly scoped, evidence-backed stage transition is safe.
- Fixed duplicate submission handling so it does not hold the original order and verifies the prevention evidence before resolving the incident.
- Fixed the broadband recovery-observation path to source scenario evidence from the persisted incident rather than an undefined local variable.

## Validation performed

- Backend: `python -m pytest -q` from `backend` — **32 tests passed**, including all six broadband scenarios, unknown-payment hold/no-retry, duplicate prevention, UTC/legacy timestamp normalization, and existing recovery/Gemini regressions.
- Broadband evidence regression coverage checks each scenario's failure stage, expected evidence fields, unrelated-field exclusions, stage leakage, and masked duplicate customer reference.
- Backend: `python -m compileall -q app tests` — **passed**.
- Frontend: `npm run build` from `frontend` — **passed**. Existing Vite chunk-size and config-loader notices remain non-blocking.
- Frontend: `npm run lint` — completed with **three non-blocking warnings** in the shared UI module and existing Dashboard/Operations effects.
- `git diff --check` — **passed**.
- Pylance syntax checks and diagnostics for the modified backend simulation and order API files — **no syntax errors or diagnostics**.
- Timestamp checks verified offsetless legacy values, explicit UTC, non-UTC offsets, model round-trips, invalid input handling, and consistent frontend local-time formatting.
- Browser route/button interaction verification was not completed; the integrated browser request was denied. Frontend build and backend endpoint tests passed.

## Missing / limitations

- All provider outcomes, API calls, reservations, and event publishing remain simulated; synthetic observations are operator-entered, not live service evidence.
- All broadband provider outcomes, alternate-warehouse reservations, dispatch events, and provisioning responses are synthetic simulator results; no carrier, payment, warehouse, or provisioning service is connected.
- The POC does not establish a 95–97% autonomous recovery rate. That metric requires representative eligible-incident data and verified outcomes; the current demo/test data is not a production benchmark.
- The dashboard and data model do not provide authentication or role-based access control.
- SLA scanning is operator-triggered; there is no scheduler.
- Recovery actions and observations are synthetic; confidence/risk routing does not replace operational authorization for real integrations.
- A live Gemini request was not made during validation. Add a newly rotated credential locally to `backend/.env` to enable it; this value is not included in the repository.
- The workflow is a proof of concept and is not production-ready for real customer or payment data.

## Priorities

1. Keep verification evidence-gated and preserve the payment/duplicate-processing safeguards.
2. Maintain regression coverage for all recovery outcomes and guided-demo branches.
3. If production integrations are later added, replace operator-entered observations with authenticated, persisted provider evidence and retain the same independent verification checks.
