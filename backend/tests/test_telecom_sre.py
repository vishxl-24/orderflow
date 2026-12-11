import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.dashboard import get_failure_distribution, get_metrics
from app.api.telecom import (
    PreflightCheckRequest,
    SRELiveLogIngestRequest,
    TelecomScenarioRunRequest,
    ingest_api_error_log,
    list_telecom_scenarios,
    run_preflight_check,
    run_telecom_scenario,
)
from app.database import Base
from app.diagnosis.scenarios import SCENARIOS
from app.models import Incident, Order, RecoveryAction, RecoveryPolicy, ServiceHealth
from app.recovery.policies import DEFAULT_POLICIES
from app.telecom.resolutions import TelecomResolutionRuntime, telecom_runtime
from app.telecom.sre_agent import classify_and_remediate_log


class TelecomSRETests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
        cls.SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=cls.engine)
        Base.metadata.create_all(bind=cls.engine)

    @classmethod
    def tearDownClass(cls):
        Base.metadata.drop_all(bind=cls.engine)
        cls.engine.dispose()

    def setUp(self):
        self.gemini_patch = patch.dict(os.environ, {"GEMINI_API_KEY": ""})
        self.gemini_patch.start()
        Base.metadata.drop_all(bind=self.engine)
        Base.metadata.create_all(bind=self.engine)
        telecom_runtime.reset()
        self.db = self.SessionFactory()
        for policy_data in DEFAULT_POLICIES:
            self.db.add(RecoveryPolicy(id=f"pol-{policy_data['name']}", **policy_data))
        for svc in (
            "10dlc_compliance",
            "number_provisioning",
            "carrier_router",
            "messaging_gateway",
            "billing_cache",
            "api_gateway",
            "oauth_auth",
            "webhook_consumer",
            "billing_ledger",
        ):
            self.db.add(ServiceHealth(id=f"sh-{svc}", service_name=svc, status="online", response_time_ms=40, error_rate=0.01))
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.gemini_patch.stop()

    def test_sre_execution_rules_strict_json_outputs(self):
        rt = TelecomResolutionRuntime()

        # 1. HTTP 400 / 415 -> Client Schema/Header Mismatch, non-retryable
        r415 = classify_and_remediate_log(
            http_status=415,
            provider_error_code="415",
            payload={"to": "(415) 555-0199"},
            runtime=rt,
        )
        j415 = r415.to_strict_json()
        self.assertEqual(j415["incident_category"], "Client Schema/Header Mismatch")
        self.assertFalse(j415["is_retryable"])
        self.assertEqual(j415["recommended_backoff_ms"], 0)
        self.assertEqual(j415["automated_action_triggered"], "tool:validate_payload_schema")
        self.assertEqual(r415.execution_details["normalized_e164"], "+14155550199")

        # 2. HTTP 401 -> Token/Scope Failure, retryable once
        r401 = classify_and_remediate_log(http_status=401, provider_error_code="401", runtime=rt)
        j401 = r401.to_strict_json()
        self.assertEqual(j401["incident_category"], "Token/Scope Failure")
        self.assertTrue(j401["is_retryable"])
        self.assertEqual(j401["automated_action_triggered"], "tool:rotate_oauth_token")
        self.assertTrue(r401.execution_details["single_replay_authorized"])

        # 3. Provider Code 4720 / HTTP 422 -> Carrier Compliance Rejection
        r4720 = classify_and_remediate_log(
            http_status=422,
            provider_error_code="4720",
            destination_number_masked="+14155550199",
            runtime=rt,
        )
        j4720 = r4720.to_strict_json()
        self.assertEqual(j4720["incident_category"], "Carrier Compliance Rejection")
        self.assertFalse(j4720["is_retryable"])
        self.assertEqual(j4720["automated_action_triggered"], "tool:add_to_suppression_list")
        preflight = rt.preflight_validate_message("+14155550199")
        self.assertFalse(preflight["allowed"])
        self.assertTrue(preflight["is_suppressed"])

        # 4. HTTP 409 -> Provisioning Race Condition
        r409 = classify_and_remediate_log(
            http_status=409,
            provider_error_code="409",
            npa_nxx="415-555",
            payload={"phone_number": "+14155550110"},
            runtime=rt,
        )
        j409 = r409.to_strict_json()
        self.assertEqual(j409["incident_category"], "Provisioning Race Condition")
        self.assertTrue(j409["is_retryable"])
        self.assertEqual(j409["automated_action_triggered"], "tool:purge_number_cache_and_reprovision")
        self.assertEqual(r409.execution_details["reprovisioned_number"], "+14155550111")

        # 5. HTTP 429 -> Rate Limit Exceeded (Retry-After + 250ms jitter)
        r429 = classify_and_remediate_log(
            http_status=429,
            provider_error_code="429",
            headers={"Retry-After": "3"},
            runtime=rt,
        )
        j429 = r429.to_strict_json()
        self.assertEqual(j429["incident_category"], "Rate Limit Exceeded")
        self.assertTrue(j429["is_retryable"])
        self.assertEqual(j429["recommended_backoff_ms"], 3250)
        self.assertEqual(j429["automated_action_triggered"], "tool:throttle_worker_queue")

        # 6. HTTP 502 / 56xx / 99xx / 503 -> Upstream Carrier Degradation
        r502 = classify_and_remediate_log(
            http_status=502,
            provider_error_code="5601",
            failure_rate_60s=0.14,
            runtime=rt,
        )
        j502 = r502.to_strict_json()
        self.assertEqual(j502["incident_category"], "Upstream Carrier Degradation")
        self.assertTrue(j502["is_retryable"])
        self.assertEqual(j502["automated_action_triggered"], "tool:failover_secondary_carrier")
        self.assertTrue(r502.execution_details["within_200ms_sla"])
        self.assertEqual(r502.execution_details["to_carrier"], "Twilio")

        r503 = classify_and_remediate_log(
            http_status=503,
            provider_error_code="503",
            failure_rate_60s=0.14,
            error_rate_10s=0.65,
            runtime=rt,
        )
        self.assertEqual(r503.execution_details["circuit_breaker"]["circuit_state"], "OPEN")
        self.assertTrue(r503.execution_details["balance_cache"]["sql_row_lock_avoided"])

        # 7. HTTP 504 on Webhook Endpoint -> Slow Webhook Consumer
        r504 = classify_and_remediate_log(
            http_status=504,
            provider_error_code="504",
            endpoint="/webhooks/bandwidth/dlr",
            runtime=rt,
        )
        j504 = r504.to_strict_json()
        self.assertEqual(j504["incident_category"], "Slow Webhook Consumer")
        self.assertTrue(j504["is_retryable"])
        self.assertEqual(j504["automated_action_triggered"], "tool:scale_webhook_workers")
        self.assertTrue(r504.execution_details["within_50ms_sla"])

        # 8. Deterministic Idempotency Keys
        key = rt.compute_idempotency_key("SUB-ACCT-001", "topup", "2026-12-09T16:00")
        first = rt.enforce_idempotency_key(idempotency_key=key)
        second = rt.enforce_idempotency_key(idempotency_key=key)
        self.assertFalse(first["duplicate_detected"])
        self.assertTrue(second["duplicate_detected"])
        self.assertEqual(first["original_receipt_id"], second["original_receipt_id"])
        self.assertEqual(second["charges_applied"], 1)

    def test_all_nine_telecom_scenarios_run_and_verify_end_to_end(self):
        scenarios_payload = list_telecom_scenarios()
        self.assertEqual(len(scenarios_payload["scenarios"]), 9)

        for scenario in SCENARIOS:
            res = run_telecom_scenario(
                TelecomScenarioRunRequest(scenario_id=scenario["id"]),
                db=self.db,
            )
            self.assertEqual(res["scenario_id"], scenario["id"])
            self.assertEqual(
                res["verification"]["status"],
                "VERIFIED",
                f"Scenario {scenario['id']} failed verification: {res['verification']}",
            )
            self.assertEqual(res["incident"]["status"], "resolved")
            sre = res["sre_output"]
            self.assertEqual(
                set(sre.keys()),
                {
                    "incident_category",
                    "is_retryable",
                    "recommended_backoff_ms",
                    "automated_action_triggered",
                    "customer_facing_message",
                },
            )
            self.assertEqual(sre["automated_action_triggered"], scenario["sre_tool"])

        self.assertEqual(self.db.query(Order).count(), 9)
        self.assertEqual(self.db.query(Incident).count(), 9)
        self.assertEqual(self.db.query(RecoveryAction).count(), 9)

        metrics = get_metrics(db=self.db)
        self.assertEqual(metrics["verified_recoveries"], 9)
        self.assertEqual(metrics["auto_recovered"], 9)
        self.assertEqual(metrics["autonomous_recovery_percentage"], 100.0)
        self.assertGreaterEqual(metrics["duplicate_charges_prevented"], 1)

        dist = get_failure_distribution(db=self.db)
        by_name = {item["name"]: item["value"] for item in dist}
        self.assertEqual(by_name["Telecom & Carrier"], 3)
        self.assertEqual(by_name["Rate Limit & Spikes"], 2)
        self.assertEqual(by_name["Payload & Auth"], 4)

    def test_preflight_and_ingest_endpoints(self):
        preflight = run_preflight_check(
            PreflightCheckRequest(destination="(415) 555-0101", campaign_id="CMP-10DLC-ACTIVE")
        )
        self.assertEqual(preflight["middleware_normalization"]["normalized_e164"], "+14155550101")
        self.assertTrue(preflight["preflight_validation"]["is_landline"])
        self.assertFalse(preflight["preflight_validation"]["allowed"])

        ingested = ingest_api_error_log(
            SRELiveLogIngestRequest(
                http_status=429,
                provider_error_code="429",
                headers={"Retry-After": "4", "X-Request-Id": "req-123"},
            ),
            db=self.db,
        )
        self.assertEqual(ingested["sre_output"]["incident_category"], "Rate Limit Exceeded")
        self.assertEqual(ingested["sre_output"]["recommended_backoff_ms"], 4250)


if __name__ == "__main__":
    unittest.main()
