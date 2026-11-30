# POC Progress

## Completed

- FastAPI + SQLAlchemy API, SQLite demo seed, order/event history, incident and service-health data.
- Rule-based diagnosis covers payment 504, inventory 503, warehouse event gaps, invalid addresses, rate limits, duplicates, unknown failures, and order/SLA delays.
- Dashboard APIs and executive charts, guided demo, order simulation, failure injection, recovery policies, approvals, audit, and optional Gemini explanation were already present.
- Restored all routed operations screens: simulator, failure lab, orders, incidents, diagnosis, resolution, approvals, audit, and policies.
- Recovery now checks approval/risk state, caps attempts, prevents repeat execution, reconciles payment before proceeding, checks warehouse event history before republishing, and verifies business outcome before resolving.
- Duplicate transaction/idempotency identifiers block order creation and create a linked incident; repeated active failure injection is idempotent. Order/incident status APIs cannot bypass verified recovery, and the SLA scan records stalled or overdue incidents in the audit history.
- Added API regression tests and project-specific run/demo documentation.
- Added Vercel and Render deployment configuration, a Vercel API-base environment variable, exact-origin CORS configuration, and deployment instructions.

## Deployment readiness

- Vercel frontend and Render API/SQLite persistent-disk configuration are prepared in `frontend/vercel.json` and `render.yaml`.
- The app is **not deployed yet**. It still needs the owner's Vercel/Render account setup, exact frontend origin, environment variables, and a persistent-disk plan.
- Public unauthenticated demo only; use synthetic data. Persistent Render storage may be paid.

## Partially complete

- Retry and provider actions are deterministic simulations, not calls to actual services; simulated backoff is recorded but does not wait in real time.
- SLA detection is invoked manually from Failure Lab; there is no scheduler.
- Gemini can optionally enrich the explanation; the rules remain authoritative and work without a key.

## Missing / limitations

- Production integrations, authentication/authorization, persisted decision-maker identity, and real asynchronous job scheduling.
- No production database migration framework; schema creation uses SQLAlchemy `create_all`.
- Existing frontend lint emits non-blocking warnings for React fast-refresh and state updates inside effects; build succeeds.

## Audit findings and fixes

- The frontend originally imported nine page modules that did not exist, and TypeScript 7 rejected the obsolete `baseUrl` option. Added a routed operations workspace and removed the obsolete compiler option.
- Recovery execution could be invoked without first evaluating policy or receiving approval; repeated approvals/actions could execute again.
- Successful actions could resolve incidents without checking the action-specific outcome, and verification could advance an order repeatedly.
- Payment timeout handling was nondeterministic; warehouse replay did not check existing event history; charts included fabricated trend values.
- Added focused API tests for payment reconciliation, inventory retry, warehouse reconciliation/republish, approval/address safeguards, rate-limit guidance, duplicate injection, and SLA detection.

## Priorities

1. **Done:** Complete and verify the safe simulated end-to-end recovery workflow.
2. **Done:** Restore the missing operations UI, tests, and setup/demo instructions.
3. **Next:** Add a real SLA scheduler and external service/provider adapters when moving beyond the local POC.
4. **Next:** Add authentication and role-based approvals before any production use.
