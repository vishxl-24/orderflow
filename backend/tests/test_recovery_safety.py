import unittest
import os
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.main as main
from app.database import Base, get_db
from app.models import (
    Approval,
    Incident,
    InvestigationTask,
    Order,
    OrderEvent,
    RecoveryAction,
    RecoveryPolicy,
    ServiceHealth,
)
from app.services.order_processing import OrderTransitionError
from app.utils.helpers import now, parse_utc_datetime


class RecoverySafetyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        cls.session_factory = sessionmaker(
            autocommit=False,
            autoflush=False,
            bind=cls.engine,
        )
        Base.metadata.create_all(bind=cls.engine)

    @classmethod
    def tearDownClass(cls):
        Base.metadata.drop_all(bind=cls.engine)
        cls.engine.dispose()

    def setUp(self):
        self.gemini_env_patch = patch.dict(os.environ, {"GEMINI_API_KEY": ""})
        self.gemini_env_patch.start()
        Base.metadata.drop_all(bind=self.engine)
        Base.metadata.create_all(bind=self.engine)

        def override_db():
            db = self.session_factory()
            try:
                yield db
            finally:
                db.close()

        main.app.dependency_overrides[get_db] = override_db
        self.create_tables_patch = patch.object(main, "create_tables")
        self.seed_patch = patch.object(main, "seed_database")
        self.create_tables_patch.start()
        self.seed_patch.start()
        self.client = TestClient(main.app)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        main.app.dependency_overrides.clear()
        self.seed_patch.stop()
        self.create_tables_patch.stop()
        self.gemini_env_patch.stop()

    def create_order(self, stage="payment"):
        response = self.client.post(
            "/api/orders",
            json={
                "customer_name": "Test Customer",
                "customer_email": "test@example.com",
                "product": "Broadband Premium",
                "quantity": 1,
                "delivery_address": "10 Test Street",
                "is_demo": True,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        order = response.json()
        if stage != "created":
            db = self.session_factory()
            row = db.query(Order).filter_by(id=order["id"]).first()
            row.current_stage = stage
            row.status = stage
            db.commit()
            db.close()
        return order

    def test_timestamps_are_normalized_to_utc_and_legacy_values_are_supported(self):
        order = self.create_order(stage="created")
        serialized = datetime.fromisoformat(order["created_at"])
        self.assertEqual(serialized.utcoffset(), timedelta(0))

        db = self.session_factory()
        try:
            row = db.query(Order).filter(Order.id == order["id"]).first()
            self.assertIsNotNone(row)
            self.assertEqual(row.created_at.utcoffset(), timedelta(0))
            row.created_at = datetime(2024, 1, 2, 3, 4, 5)
            db.commit()
            db.refresh(row)
            self.assertEqual(row.created_at, datetime(2024, 1, 2, 3, 4, 5, tzinfo=timezone.utc))
            row.created_at = datetime(
                2024,
                1,
                2,
                8,
                34,
                5,
                tzinfo=timezone(timedelta(hours=5, minutes=30)),
            )
            db.commit()
            db.refresh(row)
            self.assertEqual(row.created_at, datetime(2024, 1, 2, 3, 4, 5, tzinfo=timezone.utc))
        finally:
            db.close()

        legacy_value = parse_utc_datetime("2024-01-02T03:04:05")
        zulu_value = parse_utc_datetime("2024-01-02T03:04:05Z")
        offset_value = parse_utc_datetime("2024-01-02T08:34:05+05:30")
        self.assertEqual(legacy_value, zulu_value)
        self.assertEqual(legacy_value, offset_value)
        self.assertIsNone(parse_utc_datetime("not-a-timestamp"))

    def inject(self, order_id, failure_type, service, http_status=None, retry_after_seconds=10):
        response = self.client.post(
            "/api/simulation/inject-failure",
            json={
                "order_id": order_id,
                "failure_type": failure_type,
                "service": service,
                "severity": "high" if failure_type in ("timeout", "business_rejection") else "medium",
                "http_status": http_status,
                "retry_after_seconds": retry_after_seconds,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["incident"]

    def record_outcome(self, incident_id, outcome, delay_seconds=None):
        response = self.client.post(
            f"/api/simulation/incidents/{incident_id}/business-outcome",
            json={"outcome": outcome, "delay_seconds": delay_seconds},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_gemini_key_stays_backend_only_and_only_enriches_explanation(self):
        secret = "test-gemini-secret"
        mock_response = Mock()
        mock_response.json.return_value = {
            "steps": [
                {
                    "type": "model_output",
                    "content": [{"type": "text", "text": "Gemini explanation."}],
                }
            ]
        }
        order = self.create_order()
        with patch.dict(os.environ, {"GEMINI_API_KEY": secret}), patch(
            "app.diagnosis.gemini.requests.post", return_value=mock_response
        ) as gemini_post:
            incident = self.inject(order["id"], "timeout", "Payment", 504)
            response = self.client.post(f"/api/incidents/{incident['id']}/diagnose")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["explanation"], "Gemini explanation.")
        self.assertTrue(response.json()["is_llm_generated"])
        self.assertNotIn(secret, response.text)
        self.assertEqual(
            gemini_post.call_args.kwargs["headers"]["x-goog-api-key"],
            secret,
        )
        self.assertNotIn(secret, gemini_post.call_args.args[0])
        self.assertEqual(response.json()["recommended_action"], "verify_payment_status")

    def add_service_health(self, db, service_name, status="online"):
        row = db.query(ServiceHealth).filter_by(service_name=service_name).first()
        if row:
            row.status = status
        else:
            db.add(ServiceHealth(
                id=f"health-{service_name.lower()}",
                service_name=service_name,
                status=status,
                response_time_ms=100,
                error_rate=0.0,
            ))

    def test_payment_timeout_reconciles_then_verifies_once(self):
        order = self.create_order()
        incident = self.inject(order["id"], "timeout", "Payment", 504)
        incident_id = incident["id"]

        diagnosis = self.client.post(f"/api/incidents/{incident_id}/diagnose")
        self.assertEqual(diagnosis.status_code, 200, diagnosis.text)
        self.assertEqual(diagnosis.json()["recommended_action"], "verify_payment_status")
        self.assertEqual(
            self.client.put(
                f"/api/incidents/{incident_id}/status",
                json={"status": "resolved"},
            ).status_code,
            409,
        )
        self.assertEqual(
            self.client.post(f"/api/orders/{order['id']}/process").status_code,
            409,
        )
        self.assertEqual(
            self.client.post(f"/api/recovery/execute/{incident_id}").status_code,
            200,
        )

        first = self.client.post(f"/api/recovery/evaluate/{incident_id}").json()
        second = self.client.post(f"/api/recovery/evaluate/{incident_id}").json()
        self.assertEqual(first["decision"], "conditional")
        self.assertEqual(first["recovery_action"]["id"], second["recovery_action"]["id"])
        ledger_event = self.record_outcome(incident_id, "payment_confirmed")
        repeated_observation = self.record_outcome(incident_id, "payment_confirmed")
        self.assertEqual(repeated_observation["id"], ledger_event["id"])

        executed = self.client.post(f"/api/recovery/execute/{incident_id}")
        self.assertEqual(executed.status_code, 200, executed.text)
        self.assertEqual(executed.json()["metadata"]["payment_status"], "unknown")
        verified = self.client.post(f"/api/recovery/verify/{incident_id}")
        self.assertTrue(verified.json()["success"], verified.text)
        self.assertEqual(verified.json()["status"], "VERIFIED")
        self.assertEqual(verified.json()["evidence"]["actual_evidence"]["event_id"], ledger_event["id"])

        result = self.client.get(f"/api/orders/{order['id']}").json()
        self.assertEqual(result["current_stage"], "inventory")
        self.assertEqual(result["status"], "inventory")
        self.assertTrue(self.client.post(f"/api/recovery/verify/{incident_id}").json()["success"])
        self.assertEqual(
            self.client.get(f"/api/orders/{order['id']}").json()["current_stage"],
            "inventory",
        )
        audit = self.client.get(f"/api/audit?incident_id={incident_id}").json()
        self.assertTrue(any(row["action"] == "incident_resolved" for row in audit))
        metrics = self.client.get("/api/dashboard/metrics").json()
        self.assertEqual(metrics["total_affected_orders"], 1)
        self.assertEqual(metrics["verified_recoveries"], 1)
        self.assertEqual(metrics["unverified_or_failed_recoveries"], 0)
        self.assertEqual(metrics["duplicate_charges_prevented"], 1)
        self.assertIsNotNone(metrics["average_recovery_duration_seconds"])
        reopened = self.session_factory()
        persisted = reopened.query(RecoveryAction).filter_by(incident_id=incident_id).first()
        self.assertEqual(persisted.metadata_dict["verification"]["status"], "VERIFIED")
        self.assertEqual(persisted.metadata_dict["before_order_state"]["current_stage"], "payment")
        self.assertEqual(persisted.metadata_dict["after_order_state"]["current_stage"], "inventory")
        reopened.close()

    def test_injected_failure_runs_diagnosis_and_policy_automatically(self):
        order = self.create_order("inventory")
        response = self.client.post(
            "/api/simulation/inject-failure",
            json={
                "order_id": order["id"],
                "failure_type": "api_error",
                "service": "Inventory",
                "http_status": 503,
                "description": "Inventory service unavailable.",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        incident_id = result["incident"]["id"]
        self.assertEqual(result["automation"]["diagnosis"]["rule_id"], "R002")
        self.assertEqual(result["automation"]["recovery"]["decision"], "auto_recover")
        self.assertEqual(result["automation"]["recovery"]["recovery_action"]["status"], "succeeded")
        self.assertEqual(result["incident"]["status"], "recovering")
        self.assertEqual(result["order"]["status"], "inventory")
        self.assertEqual(self.client.get("/api/dashboard/metrics").json()["pending_verification"], 1)

        outcome = self.client.post(
            f"/api/simulation/incidents/{incident_id}/business-outcome",
            json={"outcome": "inventory_reserved"},
        )
        self.assertEqual(outcome.status_code, 200, outcome.text)
        refreshed_incident = self.client.get(f"/api/incidents/{incident_id}").json()
        refreshed_order = self.client.get(f"/api/orders/{order['id']}").json()
        self.assertEqual(refreshed_incident["status"], "resolved")
        self.assertEqual(refreshed_order["current_stage"], "warehouse")
        self.assertEqual(
            self.client.get(f"/api/recovery/{incident_id}/actions").json()[0]["metadata"]["verification"]["status"],
            "VERIFIED",
        )
        self.assertEqual(self.client.get("/api/dashboard/metrics").json()["pending_verification"], 0)

    def test_payment_observation_continues_automatic_recovery_without_manual_buttons(self):
        order = self.create_order()
        injected = self.client.post(
            "/api/simulation/inject-failure",
            json={
                "order_id": order["id"],
                "failure_type": "timeout",
                "service": "Payment",
                "http_status": 504,
                "description": "Payment gateway timeout.",
            },
        )
        self.assertEqual(injected.status_code, 200, injected.text)
        incident_id = injected.json()["incident"]["id"]
        self.assertEqual(injected.json()["automation"]["recovery"]["decision"], "conditional")
        self.assertIsNone(injected.json()["automation"]["recovery"]["execution"])

        recorded = self.client.post(
            f"/api/simulation/incidents/{incident_id}/business-outcome",
            json={"outcome": "payment_confirmed"},
        )
        self.assertEqual(recorded.status_code, 200, recorded.text)
        self.assertEqual(self.client.get(f"/api/incidents/{incident_id}").json()["status"], "resolved")
        self.assertEqual(self.client.get(f"/api/orders/{order['id']}").json()["current_stage"], "inventory")
        actions = self.client.get(f"/api/recovery/{incident_id}/actions").json()
        self.assertEqual(actions[0]["metadata"]["verification"]["status"], "VERIFIED")
        self.assertEqual(actions[0]["metadata"]["verification"]["actual_evidence"]["new_charge_attempts_recorded"], 0)

    def test_inventory_retry_and_existing_warehouse_event_are_verified(self):
        inventory_order = self.create_order("inventory")
        inventory_incident = self.inject(inventory_order["id"], "api_error", "inventory", 503)
        incident_id = inventory_incident["id"]
        evaluated = self.client.post(f"/api/recovery/evaluate/{incident_id}").json()
        self.assertEqual(evaluated["decision"], "auto_recover")
        self.assertEqual(self.client.post(f"/api/recovery/execute/{incident_id}").status_code, 200)
        self.record_outcome(incident_id, "inventory_reserved")
        inventory_verified = self.client.post(f"/api/recovery/verify/{incident_id}").json()
        self.assertEqual(inventory_verified["status"], "VERIFIED")
        inventory_action = self.client.get(f"/api/recovery/{incident_id}/actions").json()[0]
        self.assertLessEqual(inventory_action["metadata"]["attempts"], inventory_action["max_retries"])
        self.assertEqual(
            self.client.get(f"/api/orders/{inventory_order['id']}").json()["current_stage"],
            "warehouse",
        )

        warehouse_order = self.create_order("warehouse")
        db = self.session_factory()
        db.add(
            OrderEvent(
                id="existing-warehouse-ack",
                order_id=warehouse_order["id"],
                event_type="warehouse_acknowledged",
                stage="warehouse",
                service="Warehouse",
                description="Acknowledgement already recorded.",
                status="success",
            )
        )
        db.commit()
        db.close()

        warehouse_incident = self.inject(warehouse_order["id"], "missing_event", "warehouse")
        wid = warehouse_incident["id"]
        self.client.post(f"/api/recovery/evaluate/{wid}")
        self.assertEqual(self.client.post(f"/api/recovery/execute/{wid}").status_code, 200)
        self.assertTrue(self.client.post(f"/api/recovery/verify/{wid}").json()["success"])
        action = self.client.get(f"/api/recovery/{wid}/actions").json()[0]
        self.assertTrue(action["metadata"]["event_already_present"])
        self.assertFalse(action["metadata"]["event_replayed"])

        missing_event_order = self.create_order("warehouse")
        missing_event_incident = self.inject(
            missing_event_order["id"],
            "missing_event",
            "warehouse",
        )
        mid = missing_event_incident["id"]
        self.client.post(f"/api/recovery/evaluate/{mid}")
        self.assertEqual(self.client.post(f"/api/recovery/execute/{mid}").status_code, 200)
        self.record_outcome(mid, "warehouse_event_processed")
        self.assertEqual(self.client.post(f"/api/recovery/verify/{mid}").json()["status"], "VERIFIED")
        replayed_events = self.client.get(f"/api/orders/{missing_event_order['id']}/timeline").json()
        self.assertTrue(any(event["event_type"] == "warehouse_replay_observed" for event in replayed_events))

    def test_sensitive_address_action_requires_approval_and_never_edits_address(self):
        order = self.create_order("logistics")
        incident = self.inject(order["id"], "business_rejection", "logistics", 422)
        incident_id = incident["id"]

        evaluation = self.client.post(f"/api/recovery/evaluate/{incident_id}").json()
        self.assertEqual(evaluation["decision"], "requires_approval")
        self.assertIsNotNone(evaluation["approval"])
        self.assertEqual(self.client.post(f"/api/recovery/execute/{incident_id}").status_code, 409)

        approval_id = evaluation["approval"]["id"]
        approved = self.client.post(
            f"/api/approvals/{approval_id}/approve",
            json={"reviewer": "test-reviewer", "notes": "Send correction request only."},
        )
        self.assertEqual(approved.status_code, 200, approved.text)
        self.assertEqual(
            self.client.get(f"/api/orders/{order['id']}").json()["delivery_address"],
            "10 Test Street",
        )
        self.assertEqual(self.client.get(f"/api/orders/{order['id']}").json()["status"], "on_hold")
        self.assertEqual(self.client.get(f"/api/incidents/{incident_id}").json()["status"], "investigation_required")
        self.assertEqual(self.client.post(f"/api/approvals/{approval_id}/approve").status_code, 409)

    def test_approval_workflow_executes_and_verifies_only_after_review(self):
        db = self.session_factory()
        db.add(RecoveryPolicy(
            id="payment-approval-policy",
            name="payment_reconciliation",
            failure_type="timeout",
            risk_level="medium",
            auto_recover=True,
            max_retries=1,
            retry_delay_seconds=10,
            backoff_multiplier=1.0,
            confidence_threshold=0.85,
            require_approval=True,
            sla_threshold_minutes=30,
            enabled=True,
            description="Review reconciliation before execution.",
        ))
        db.commit()
        db.close()

        order = self.create_order()
        incident = self.inject(order["id"], "timeout", "Payment", 504)
        self.record_outcome(incident["id"], "payment_confirmed")

        evaluation = self.client.post(f"/api/recovery/evaluate/{incident['id']}").json()
        self.assertEqual(evaluation["decision"], "requires_approval")
        self.assertIsNotNone(evaluation["approval"])
        self.assertIsNone(evaluation["execution"])
        approval_id = evaluation["approval"]["id"]
        assigned = self.client.post(
            f"/api/approvals/{approval_id}/assign",
            json={"reviewer": "payment-reviewer"},
        )
        self.assertEqual(assigned.status_code, 200, assigned.text)
        approved = self.client.post(
            f"/api/approvals/{approval_id}/approve",
            json={"reviewer": "payment-reviewer", "notes": "Ledger observation reviewed."},
        )
        self.assertEqual(approved.status_code, 200, approved.text)
        self.assertEqual(approved.json()["reviewer"], "payment-reviewer")
        self.assertEqual(
            approved.json()["recovery_action"]["metadata"]["verification"]["status"],
            "VERIFIED",
        )
        self.assertEqual(self.client.get(f"/api/incidents/{incident['id']}").json()["status"], "resolved")
        audit = self.client.get(f"/api/audit?incident_id={incident['id']}").json()
        self.assertTrue(any(event["action"] == "approval_assigned" for event in audit))
        self.assertTrue(any(event["action"] == "human_approval_granted" for event in audit))
        self.assertEqual(self.client.post(f"/api/approvals/{approval_id}/approve").status_code, 409)

    def test_rejected_approval_stays_unresolved_and_routes_to_investigation(self):
        order = self.create_order("logistics")
        incident = self.inject(order["id"], "business_rejection", "logistics", 422)
        evaluation = self.client.post(f"/api/recovery/evaluate/{incident['id']}").json()
        approval_id = evaluation["approval"]["id"]
        rejected = self.client.post(
            f"/api/approvals/{approval_id}/reject",
            json={"reviewer": "ops-reviewer", "notes": "Need customer evidence first."},
        )
        self.assertEqual(rejected.status_code, 200, rejected.text)
        self.assertEqual(rejected.json()["status"], "rejected")
        self.assertEqual(self.client.get(f"/api/incidents/{incident['id']}").json()["status"], "investigation_required")
        tasks = self.client.get("/api/investigations").json()
        self.assertTrue(any(task["incident_id"] == incident["id"] and task["status"] == "open" for task in tasks))
        self.assertEqual(self.client.get(f"/api/orders/{order['id']}").json()["delivery_address"], "10 Test Street")
        audit = self.client.get(f"/api/audit?incident_id={incident['id']}").json()
        self.assertTrue(any(event["action"] == "human_approval_rejected" for event in audit))

    def test_order_delay_safe_stage_transition_auto_executes_and_verifies(self):
        order = self.create_order("inventory")
        db = self.session_factory()
        order_row = db.query(Order).filter_by(id=order["id"]).first()
        order_row.updated_at = now() - timedelta(minutes=90)
        db.add(OrderEvent(
            id="order-delay-stage-entry",
            order_id=order["id"],
            event_type="stage_inventory",
            stage="inventory",
            service="Inventory",
            description="Persisted transition into inventory.",
            status="success",
        ))
        self.add_service_health(db, "Inventory")
        self.add_service_health(db, "Warehouse")
        db.commit()
        db.close()

        scan = self.client.post("/api/simulation/detect-sla")
        self.assertEqual(scan.status_code, 200, scan.text)
        incident = next(item for item in scan.json()["incidents"] if item["order_id"] == order["id"])
        self.assertEqual(incident["status"], "resolved")
        evaluation = self.client.get(f"/api/recovery/{incident['id']}/actions").json()[0]["metadata"]
        self.assertEqual(evaluation["decision"], "auto_recover")
        self.assertEqual(evaluation["diagnosis_risk_level"], "medium")
        self.assertEqual(evaluation["action_risk_level"], "low")
        self.assertTrue(evaluation["automation_eligible"])
        self.assertEqual(evaluation["execution"]["status"], "succeeded")
        self.assertEqual(evaluation["verification"]["status"], "VERIFIED")

        resolved_order = self.client.get(f"/api/orders/{order['id']}").json()
        self.assertEqual(resolved_order["current_stage"], "warehouse")
        self.assertEqual(resolved_order["status"], "warehouse")
        events = self.client.get(f"/api/orders/{order['id']}/timeline").json()
        transition_events = [
            event for event in events
            if event["event_type"] == "stage_warehouse"
            and event["metadata"].get("recovery_action_id")
        ]
        self.assertEqual(len(transition_events), 1)
        self.assertEqual(
            self.client.post(f"/api/recovery/execute/{incident['id']}").status_code,
            200,
        )
        self.assertEqual(self.client.get(f"/api/orders/{order['id']}").json()["current_stage"], "warehouse")

        db = self.session_factory()
        saved = db.query(RecoveryAction).filter_by(incident_id=incident["id"]).first()
        self.assertEqual(saved.metadata_dict["before_order_state"]["current_stage"], "inventory")
        self.assertEqual(saved.metadata_dict["after_order_state"]["current_stage"], "warehouse")
        self.assertEqual(saved.metadata_dict["verification"]["status"], "VERIFIED")
        db.close()

    def test_stage_transition_failure_persists_recovery_audit(self):
        order = self.create_order("inventory")
        db = self.session_factory()
        order_row = db.query(Order).filter_by(id=order["id"]).first()
        order_row.updated_at = now() - timedelta(minutes=90)
        db.add(OrderEvent(
            id="order-delay-stage-entry-audit",
            order_id=order["id"],
            event_type="stage_inventory",
            stage="inventory",
            service="Inventory",
            description="Persisted transition into inventory.",
            status="success",
        ))
        self.add_service_health(db, "Inventory")
        self.add_service_health(db, "Warehouse", "offline")
        db.commit()
        db.close()

        scan = self.client.post("/api/simulation/detect-sla").json()
        incident = next(item for item in scan["incidents"] if item["order_id"] == order["id"])
        tasks = self.client.get("/api/investigations").json()
        task = next(item for item in tasks if item["incident_id"] == incident["id"])
        db = self.session_factory()
        self.add_service_health(db, "Warehouse", "online")
        db.commit()
        db.close()
        completed = self.client.post(
            f"/api/investigations/{task['id']}/complete",
            json={"findings": "Service health recovered; retry the safe transition."},
        )
        self.assertEqual(completed.status_code, 200, completed.text)

        with patch(
            "app.recovery.orchestrator.advance_order_stage",
            side_effect=OrderTransitionError("A concurrent business blocker appeared."),
        ):
            response = self.client.post(f"/api/recovery/evaluate/{incident['id']}")
        self.assertEqual(response.status_code, 409)

        audit = self.client.get(f"/api/audit?incident_id={incident['id']}").json()
        failure_audit = next(
            row for row in audit
            if row["action"] == "recovery_action_resume_order_processing"
            and row["description"] == "A concurrent business blocker appeared."
        )
        self.assertEqual(failure_audit["metadata"]["execution"]["status"], "failed")
        self.assertEqual(failure_audit["metadata"]["after_order_state"]["current_stage"], "inventory")
        self.assertEqual(self.client.get(f"/api/orders/{order['id']}").json()["current_stage"], "inventory")

    def test_order_delay_without_safe_action_routes_through_investigation_and_reevaluation(self):
        order = self.create_order("inventory")
        db = self.session_factory()
        order_row = db.query(Order).filter_by(id=order["id"]).first()
        order_row.updated_at = now() - timedelta(minutes=90)
        db.add(OrderEvent(
            id="order-delay-stage-entry-recheck",
            order_id=order["id"],
            event_type="stage_inventory",
            stage="inventory",
            service="Inventory",
            description="Persisted transition into inventory.",
            status="success",
        ))
        self.add_service_health(db, "Inventory")
        self.add_service_health(db, "Warehouse", "offline")
        db.commit()
        db.close()

        detected = self.client.post("/api/simulation/detect-sla").json()
        incident = next(item for item in detected["incidents"] if item["order_id"] == order["id"])
        first = self.client.get(f"/api/recovery/{incident['id']}/actions").json()[0]["metadata"]
        self.assertEqual(first["decision"], "investigation_required")
        self.assertFalse(first["automation_eligible"])
        self.assertEqual(self.client.get("/api/approvals").json(), [])
        self.assertEqual(self.client.get(f"/api/orders/{order['id']}").json()["current_stage"], "inventory")

        tasks = self.client.get("/api/investigations").json()
        task = next(item for item in tasks if item["incident_id"] == incident["id"])
        self.assertEqual(task["status"], "open")
        started = self.client.post(
            f"/api/investigations/{task['id']}/start",
            json={"assigned_to": "operations-reviewer"},
        )
        self.assertEqual(started.status_code, 200, started.text)
        db = self.session_factory()
        self.add_service_health(db, "Warehouse", "online")
        db.commit()
        db.close()
        completed = self.client.post(
            f"/api/investigations/{task['id']}/complete",
            json={"findings": "Warehouse service restored; stage history confirms safe progression."},
        )
        self.assertEqual(completed.status_code, 200, completed.text)
        self.assertEqual(completed.json()["status"], "completed")
        self.assertEqual(completed.json()["incident"]["status"], "open")

        reevaluated = self.client.post(f"/api/recovery/evaluate/{incident['id']}")
        self.assertEqual(reevaluated.status_code, 200, reevaluated.text)
        result = reevaluated.json()
        self.assertEqual(result["decision"], "auto_recover")
        self.assertEqual(result["verification"]["status"], "VERIFIED")
        actions = self.client.get(f"/api/recovery/{incident['id']}/actions").json()
        self.assertEqual(len(actions), 2)

    def test_legacy_escalation_is_backfilled_and_unknown_confidence_is_unavailable(self):
        order = self.create_order("provisioning")
        incident = self.inject(order["id"], "unknown", "Provisioning")
        diagnosis = self.client.post(f"/api/incidents/{incident['id']}/diagnose")
        self.assertEqual(diagnosis.status_code, 200, diagnosis.text)
        self.assertIsNone(diagnosis.json()["confidence"])
        self.assertEqual(diagnosis.json()["cause_status"], "unknown")

        db = self.session_factory()
        db.query(Incident).filter_by(id=incident["id"]).first().status = "escalated"
        db.commit()
        db.close()
        tasks = self.client.get("/api/investigations").json()
        task = next(item for item in tasks if item["incident_id"] == incident["id"])
        self.assertEqual(task["status"], "open")
        self.assertEqual(self.client.get(f"/api/incidents/{incident['id']}").json()["status"], "investigation_required")

    def test_payment_not_found_stays_unrecovered_and_rate_limit_respects_retry_after(self):
        order = self.create_order()
        incident = self.inject(order["id"], "timeout", "Payment", 504)
        db = self.session_factory()
        row = db.query(Order).filter_by(id=order["id"]).first()
        row.incidents[0].evidence = {"simulated_payment_status": "not_found"}
        db.commit()
        db.close()
        iid = incident["id"]
        self.client.post(f"/api/recovery/evaluate/{iid}")
        self.record_outcome(iid, "payment_not_found")
        self.assertEqual(self.client.post(f"/api/recovery/execute/{iid}").status_code, 200)
        unverified = self.client.post(f"/api/recovery/verify/{iid}").json()
        self.assertFalse(unverified["success"])
        self.assertEqual(unverified["status"], "UNKNOWN")
        self.assertEqual(unverified["incident_status"], "investigation_required")
        self.assertEqual(self.client.get(f"/api/orders/{order['id']}").json()["current_stage"], "payment")
        actions = self.client.get(f"/api/recovery/{iid}/actions").json()
        self.assertEqual(actions[0]["action_type"], "verify_payment_status")
        self.assertEqual(actions[0]["metadata"]["payment_status"], "not_found")

        rate_order = self.create_order()
        rate_incident = self.inject(rate_order["id"], "rate_limit", "payment", 429, 42)
        rid = rate_incident["id"]
        self.client.post(f"/api/recovery/evaluate/{rid}")
        self.assertEqual(self.client.post(f"/api/recovery/execute/{rid}").status_code, 200)
        self.record_outcome(rid, "rate_limit_retry_succeeded", delay_seconds=42)
        self.assertEqual(self.client.post(f"/api/recovery/verify/{rid}").json()["status"], "VERIFIED")
        rate_action = self.client.get(f"/api/recovery/{rid}/actions").json()[0]
        self.assertEqual(rate_action["metadata"]["retry_after_seconds"], 42)
        self.assertLessEqual(rate_action["metadata"]["attempts"], rate_action["max_retries"])

    def test_api_success_with_failed_inventory_outcome_is_not_verified(self):
        order = self.create_order("inventory")
        incident = self.inject(order["id"], "api_error", "inventory", 503)
        incident_id = incident["id"]
        self.client.post(f"/api/recovery/evaluate/{incident_id}")
        executed = self.client.post(f"/api/recovery/execute/{incident_id}")
        self.assertEqual(executed.status_code, 200, executed.text)
        self.assertEqual(executed.json()["status"], "succeeded")

        self.record_outcome(incident_id, "inventory_unavailable")
        result = self.client.post(f"/api/recovery/verify/{incident_id}").json()
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(result["incident_status"], "recovery_failed")
        self.assertEqual(self.client.get(f"/api/orders/{order['id']}").json()["status"], "on_hold")
        metrics = self.client.get("/api/dashboard/metrics").json()
        self.assertEqual(metrics["verified_recoveries"], 0)
        self.assertEqual(metrics["unverified_or_failed_recoveries"], 1)
        self.assertIsNone(metrics["average_recovery_duration_seconds"])

    def test_missing_payment_observation_is_unknown_and_never_blindly_retried(self):
        order = self.create_order()
        incident = self.inject(order["id"], "timeout", "Payment", 504)
        incident_id = incident["id"]
        self.client.post(f"/api/recovery/evaluate/{incident_id}")
        execution = self.client.post(f"/api/recovery/execute/{incident_id}").json()
        self.assertEqual(execution["metadata"]["payment_status"], "unknown")
        db = self.session_factory()
        db.query(Incident).filter_by(id=incident_id).first().status = "resolved"
        db.commit()
        db.close()
        result = self.client.post(f"/api/recovery/verify/{incident_id}").json()
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["incident_status"], "investigation_required")
        self.assertEqual(result["order_status"], "on_hold")
        self.assertEqual(self.client.get(f"/api/orders/{order['id']}").json()["current_stage"], "payment")
        late_observation = self.client.post(
            f"/api/simulation/incidents/{incident_id}/business-outcome",
            json={"outcome": "payment_confirmed"},
        )
        self.assertEqual(late_observation.status_code, 200, late_observation.text)

    def test_resolved_incident_without_any_recovery_proof_is_reopened(self):
        order = self.create_order()
        incident = self.inject(order["id"], "timeout", "Payment", 504)
        db = self.session_factory()
        db.query(Incident).filter_by(id=incident["id"]).first().status = "resolved"
        db.commit()
        db.close()

        result = self.client.post(f"/api/recovery/verify/{incident['id']}").json()
        self.assertEqual(result["status"], "PENDING")
        self.assertEqual(result["incident_status"], "investigation_required")
        self.assertEqual(result["order_status"], "on_hold")
        tasks = self.client.get("/api/investigations").json()
        self.assertTrue(any(task["incident_id"] == incident["id"] for task in tasks))

    def test_failed_recovery_is_persisted_and_verification_is_failed(self):
        order = self.create_order()
        incident = self.inject(order["id"], "timeout", "Payment", 504)
        incident_id = incident["id"]
        self.client.post(f"/api/recovery/evaluate/{incident_id}")
        db = self.session_factory()
        action = db.query(RecoveryAction).filter_by(incident_id=incident_id).first()
        action.status = "failed"
        action.error = "Simulated executor failure."
        db.commit()
        db.close()

        result = self.client.post(f"/api/recovery/verify/{incident_id}").json()
        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(result["order_status"], "on_hold")
        self.assertIn("Simulated executor failure", result["message"])

    def test_guided_demo_uses_normal_workflow_and_unknown_result_is_safe(self):
        start = self.client.post(
            "/api/simulation/run-demo",
            json={"payment_outcome": "payment_unknown"},
        )
        self.assertEqual(start.status_code, 200, start.text)
        state = start.json()
        for _ in range(100):
            state = self.client.get("/api/simulation/demo-status").json()
            if state["status"] in ("completed", "failed"):
                break
            time.sleep(0.02)
        self.assertEqual(state["status"], "completed", state)
        self.assertEqual(state["final_result"], "UNKNOWN")
        self.assertTrue(state["order_id"])
        self.assertTrue(state["incident_id"])
        self.assertTrue(state["result"]["audit_id"])
        self.assertEqual(state["result"]["order_status"], "on_hold")
        self.assertEqual(state["result"]["current_stage"], "payment")
        audit_rows = self.client.get(f"/api/audit?incident_id={state['incident_id']}").json()
        self.assertTrue(any(row["id"] == state["result"]["audit_id"] for row in audit_rows))
        self.assertEqual(self.client.post("/api/simulation/reset-demo").status_code, 200)

    def test_guided_demo_verified_path_and_repeat_after_reset(self):
        first = self.client.post(
            "/api/simulation/run-demo",
            json={"payment_outcome": "payment_confirmed"},
        )
        self.assertEqual(first.status_code, 200, first.text)
        first_state = first.json()
        for _ in range(100):
            first_state = self.client.get("/api/simulation/demo-status").json()
            if first_state["status"] in ("completed", "failed"):
                break
            time.sleep(0.02)
        self.assertEqual(first_state["status"], "completed", first_state)
        self.assertEqual(first_state["final_result"], "VERIFIED")
        self.assertEqual(first_state["result"]["current_stage"], "inventory")
        self.assertEqual(first_state["result"]["order_status"], "inventory")
        self.assertEqual(first_state["result"]["before_order_state"]["current_stage"], "payment")
        self.assertEqual(first_state["result"]["after_order_state"]["current_stage"], "inventory")

        self.assertEqual(self.client.post("/api/simulation/reset-demo").status_code, 200)
        second = self.client.post(
            "/api/simulation/run-demo",
            json={"payment_outcome": "payment_unknown"},
        )
        self.assertEqual(second.status_code, 200, second.text)
        second_state = second.json()
        for _ in range(100):
            second_state = self.client.get("/api/simulation/demo-status").json()
            if second_state["status"] in ("completed", "failed"):
                break
            time.sleep(0.02)
        self.assertEqual(second_state["status"], "completed", second_state)
        self.assertEqual(second_state["final_result"], "UNKNOWN")
        self.assertNotEqual(first_state["order_id"], second_state["order_id"])
        self.assertEqual(len(self.client.get("/api/orders").json()), 2)

    def test_repeated_failure_injection_reuses_open_incident(self):
        order = self.create_order("inventory")
        payload = {
            "order_id": order["id"],
            "failure_type": "api_error",
            "service": "inventory",
            "http_status": 503,
        }
        first = self.client.post("/api/simulation/inject-failure", json=payload).json()
        second = self.client.post("/api/simulation/inject-failure", json=payload).json()
        self.assertEqual(first["incident"]["id"], second["incident"]["id"])
        self.assertTrue(second["duplicate_injection"])
        self.assertEqual(len(self.client.get("/api/incidents").json()), 1)

    def test_duplicate_transaction_identifier_creates_incident_without_second_order(self):
        body = {
            "customer_name": "Test Customer",
            "customer_email": "test@example.com",
            "product": "Broadband Premium",
            "quantity": 1,
            "delivery_address": "10 Test Street",
            "metadata": {"transaction_id": "tx-demo-123"},
        }
        created = self.client.post("/api/orders", json=body)
        self.assertEqual(created.status_code, 200, created.text)
        duplicate = self.client.post("/api/orders", json=body)
        self.assertEqual(duplicate.status_code, 409, duplicate.text)
        self.assertIn("No duplicate order was created", duplicate.json()["detail"]["message"])
        self.assertTrue(duplicate.json()["detail"]["incident_id"])

        orders = self.client.get("/api/orders").json()
        incidents = self.client.get("/api/incidents").json()
        self.assertEqual(len(orders), 1)
        self.assertEqual(len(incidents), 1)
        self.assertEqual(incidents[0]["failure_type"], "duplicate_order")
        self.assertEqual(incidents[0]["order_id"], created.json()["id"])
        self.assertEqual(orders[0]["status"], "created")
        self.assertTrue(incidents[0]["evidence"]["duplicate_creation_blocked"])
        self.assertEqual(incidents[0]["status"], "resolved")
        actions = self.client.get(f"/api/recovery/{incidents[0]['id']}/actions").json()
        self.assertEqual(actions[0]["action_type"], "duplicate_order_check")
        self.assertEqual(actions[0]["metadata"]["verification"]["status"], "VERIFIED")
        self.assertEqual(
            actions[0]["metadata"]["verification"]["actual_evidence"]["matching_order_count"],
            1,
        )
        metrics = self.client.get("/api/dashboard/metrics").json()
        self.assertEqual(metrics["auto_recovered"], 1)
        self.assertEqual(metrics["autonomous_recovery_percentage"], 100.0)
        self.assertEqual(metrics["human_intervention_cases"], 0)
        self.assertEqual(metrics["recovery_failures"], 0)
        self.assertGreaterEqual(metrics["customer_notifications"], 2)
        self.assertIsNotNone(metrics["average_detection_time_seconds"])

    def test_sla_scan_detects_stuck_orders_without_duplicate_incidents(self):
        order = self.create_order("inventory")
        db = self.session_factory()
        row = db.query(Order).filter_by(id=order["id"]).first()
        row.updated_at = now() - timedelta(minutes=90)
        db.commit()
        db.close()

        detected = self.client.post("/api/simulation/detect-sla").json()
        self.assertEqual(detected["detected"], 1)
        self.assertEqual(detected["incidents"][0]["failure_type"], "order_delay")
        self.assertEqual(detected["incidents"][0]["status"], "investigation_required")
        scan_row = detected["scan_results"][0]
        self.assertEqual(scan_row["order_id"], order["id"])
        self.assertEqual(scan_row["current_stage"], "inventory")
        self.assertEqual(scan_row["expected_next_event"], "stage_warehouse")
        self.assertEqual(scan_row["likely_blocking_service"], "Inventory")
        self.assertGreaterEqual(scan_row["delay_seconds"], 60 * 60)
        self.assertEqual(self.client.get(f"/api/orders/{order['id']}").json()["status"], "inventory")

        repeated = self.client.post("/api/simulation/detect-sla").json()
        self.assertEqual(repeated["detected"], 0)
        self.assertEqual(len(repeated["scan_results"]), 1)
        self.assertEqual(repeated["scan_results"][0]["incident_id"], scan_row["incident_id"])
        self.assertEqual(len(self.client.get("/api/incidents").json()), 1)

    def test_sla_scan_detects_deadline_breach_without_changing_order(self):
        order = self.create_order("warehouse")
        db = self.session_factory()
        row = db.query(Order).filter_by(id=order["id"]).first()
        row.sla_deadline = now() - timedelta(minutes=25)
        db.commit()
        db.close()

        response = self.client.post("/api/simulation/detect-sla")
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["detected"], 1)
        self.assertEqual(result["scan_results"][0]["failure_type"], "sla_breach")
        self.assertEqual(result["scan_results"][0]["current_stage"], "warehouse")
        self.assertEqual(result["scan_results"][0]["likely_blocking_service"], "Warehouse")
        self.assertEqual(self.client.get(f"/api/orders/{order['id']}").json()["status"], "warehouse")

    def test_sla_breach_automatically_resumes_only_with_safe_evidence(self):
        order = self.create_order("inventory")
        db = self.session_factory()
        row = db.query(Order).filter_by(id=order["id"]).first()
        row.updated_at = now() - timedelta(minutes=90)
        row.sla_deadline = now() - timedelta(minutes=20)
        db.add(OrderEvent(
            id="sla-safe-stage-entry",
            order_id=order["id"],
            event_type="stage_inventory",
            stage="inventory",
            service="Inventory",
            description="Order reached inventory stage.",
            status="success",
        ))
        self.add_service_health(db, "Inventory")
        self.add_service_health(db, "Warehouse")
        db.commit()
        db.close()

        response = self.client.post("/api/simulation/detect-sla")
        self.assertEqual(response.status_code, 200, response.text)
        incident = next(item for item in response.json()["incidents"] if item["order_id"] == order["id"])
        self.assertEqual(incident["failure_type"], "sla_breach")
        self.assertEqual(incident["status"], "resolved")
        self.assertEqual(self.client.get(f"/api/orders/{order['id']}").json()["current_stage"], "warehouse")
        action = self.client.get(f"/api/recovery/{incident['id']}/actions").json()[0]
        self.assertEqual(action["action_type"], "resume_order_processing")
        self.assertEqual(action["metadata"]["verification"]["status"], "VERIFIED")

    def test_failure_lab_scenarios_include_business_preview_for_all_nine(self):
        response = self.client.get("/api/simulation/scenarios")
        self.assertEqual(response.status_code, 200, response.text)
        scenarios = response.json()
        self.assertEqual(len(scenarios), 9)
        for scenario in scenarios:
            for field in (
                "error_code",
                "blocked_stage",
                "expected_behavior",
                "business_impact",
                "expected_diagnosis",
                "recovery_policy",
                "verification_condition",
            ):
                self.assertTrue(scenario.get(field), f"{scenario['name']} is missing {field}")

    def test_failure_injection_rejects_wrong_stage_and_held_orders(self):
        order = self.create_order("payment")
        wrong_stage = self.client.post(
            "/api/simulation/inject-failure",
            json={
                "order_id": order["id"],
                "failure_type": "api_error",
                "service": "inventory",
                "http_status": 503,
            },
        )
        self.assertEqual(wrong_stage.status_code, 409)
        self.assertIn("requires order stage 'inventory'", wrong_stage.json()["detail"])

        hold = self.client.put(
            f"/api/orders/{order['id']}/status",
            json={"status": "on_hold"},
        )
        self.assertEqual(hold.status_code, 200, hold.text)
        blocked = self.client.post(
            "/api/simulation/inject-failure",
            json={
                "order_id": order["id"],
                "failure_type": "timeout",
                "service": "Payment",
                "http_status": 504,
            },
        )
        self.assertEqual(blocked.status_code, 409)
        self.assertIn("already on hold", blocked.json()["detail"])

    def test_six_broadband_scenarios_run_through_persisted_recovery(self):
        expected = {
            "payment-timeout": "VERIFIED",
            "router-out-of-stock": "VERIFIED",
            "duplicate-order": "VERIFIED",
            "provisioning-failure": "VERIFIED",
            "missing-dispatch-event": "VERIFIED",
            "address-serviceability": "PENDING",
        }
        failure_stages = {
            "payment-timeout": "payment",
            "router-out-of-stock": "inventory",
            "duplicate-order": "created",
            "provisioning-failure": "provisioning",
            "missing-dispatch-event": "warehouse",
            "address-serviceability": "logistics",
        }
        forbidden_evidence = {
            "payment-timeout": {"Router product / SKU", "Original warehouse ID", "Validated PIN code"},
            "router-out-of-stock": {"Payment gateway", "Payment transaction ID", "Rejection reason"},
            "duplicate-order": {"Payment gateway", "Router product / SKU", "Validated PIN code"},
            "provisioning-failure": {"Payment gateway", "Dispatch reference", "Validated PIN code"},
            "missing-dispatch-event": {"Payment gateway", "Router product / SKU", "Rejection reason"},
            "address-serviceability": {"Payment gateway", "Dispatch reference", "Connection reference"},
        }
        for scenario_id, verification_status in expected.items():
            before_count = len(self.client.get("/api/orders").json())
            response = self.client.post(
                "/api/simulation/broadband/run",
                json={"scenario_id": scenario_id},
            )
            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertEqual(result["scenario_id"], scenario_id)
            self.assertEqual(len(self.client.get("/api/orders").json()), before_count + 1)
            self.assertTrue(result["order"]["is_demo"])
            self.assertEqual(result["incident"]["order_id"], result["order"]["id"])
            self.assertEqual(
                result["verification"]["status"],
                verification_status,
                f"{scenario_id}: action={result['recovery_action']!r}; verification={result['verification']!r}",
            )
            self.assertTrue(result["timeline"])
            self.assertTrue(result["audit"])
            self.assertNotIn("delivery_address", result["order"])
            self.assertNotIn("customer_name", result["order"])
            self.assertNotIn("evidence", result["incident"])
            self.assertNotIn("metadata", result["recovery_action"] or {})
            self.assertTrue(all("metadata" not in event for event in result["timeline"]))
            self.assertTrue(all(
                item["value"] not in (None, "", [], {})
                for item in result["diagnostic_evidence"] + result["recovery_evidence"]
            ))
            self.assertFalse(any(
                item["incident_id"] == result["incident"]["id"]
                for item in self.client.get("/api/approvals").json()
            ))
            self.assertFalse(any(
                item["incident_id"] == result["incident"]["id"]
                for item in self.client.get("/api/investigations").json()
            ))
            if scenario_id != "duplicate-order":
                failure_events = [
                    event for event in result["timeline"]
                    if event["event_type"].startswith("injected_")
                ]
                self.assertEqual(len(failure_events), 1)
                self.assertEqual(failure_events[0]["status"], "failure")
            if scenario_id == "payment-timeout":
                timeout_event = next(
                    event for event in result["timeline"]
                    if event["event_type"] == "injected_timeout"
                )
                self.assertEqual(timeout_event["http_status"], 504)
                self.assertEqual(
                    next(
                        item["value"] for item in result["recovery_evidence"]
                        if item["label"] == "Idempotency verification"
                    ),
                    "No additional charge attempt recorded",
                )
                self.assertIn(
                    "Payment gateway",
                    [item["label"] for item in result["diagnostic_evidence"]],
                )
                self.assertNotIn(
                    "Warehouse ID",
                    [item["label"] for item in result["diagnostic_evidence"]],
                )
            if scenario_id == "address-serviceability":
                self.assertEqual(result["order"]["status"], "on_hold")
                self.assertNotIn("Address", " ".join(
                    item["label"] for item in result["diagnostic_evidence"]
                ))
                persisted_order = next(
                    item for item in self.client.get("/api/orders").json()
                    if item["id"] == result["order"]["id"]
                )
                self.assertEqual(persisted_order["delivery_address"], "42 Demo Street, Exampletown")
                self.assertIn(
                    "customer_correction_requested",
                    [event["event_type"] for event in result["timeline"]],
                )

            scenario_evidence_labels = {
                "payment-timeout": {"Ledger lookup result", "Idempotency verification"},
                "router-out-of-stock": {"Stock reservation result", "Available quantity at eligible warehouses"},
                "duplicate-order": {"Duplicate request ID", "Duplicate payment prevention"},
                "provisioning-failure": {"Latest provisioning response", "Activation verification result"},
                "missing-dispatch-event": {"Event search result", "Event replay result", "Dispatch confirmation"},
                "address-serviceability": {"Rejection reason", "Submitted address unchanged"},
            }[scenario_id]
            response_labels = {
                item["label"]
                for item in result["diagnostic_evidence"] + result["recovery_evidence"]
            }
            self.assertTrue(scenario_evidence_labels.issubset(response_labels), scenario_id)
            self.assertFalse(response_labels.intersection(forbidden_evidence[scenario_id]), scenario_id)
            self.assertNotIn("customer_email", str(result))
            self.assertNotIn("delivery_address", str(result))
            scenario_failure_event = next(
                (
                    event for event in result["timeline"]
                    if event["event_type"].startswith("injected_")
                    or event["event_type"] == "duplicate_order_blocked"
                ),
                None,
            )
            self.assertIsNotNone(scenario_failure_event, scenario_id)
            self.assertEqual(scenario_failure_event["stage"], failure_stages[scenario_id])
            for event in result["timeline"]:
                labels = {item["label"] for item in event["evidence"]}
                if event["stage"] != "payment":
                    self.assertFalse(
                        labels.intersection({
                            "Payment gateway",
                            "Transaction reference",
                            "Ledger result",
                            "Payment status",
                        }),
                        f"Payment evidence leaked into {event['stage']}: {labels}",
                    )
                if event["stage"] != "inventory":
                    self.assertNotIn("Router SKU", labels, labels)
                if event["stage"] != "warehouse":
                    self.assertNotIn("Dispatch reference", labels, labels)
                if event["stage"] != "provisioning":
                    self.assertNotIn("Connection reference", labels, labels)
                if event["stage"] != "logistics":
                    self.assertNotIn("Validated PIN code", labels, labels)
            if scenario_id == "duplicate-order":
                masked_reference = next(
                    item["value"] for item in result["diagnostic_evidence"]
                    if item["label"] == "Customer reference"
                )
                self.assertEqual(masked_reference, "DEMO-CUST-****")

    def test_broadband_payment_unknown_holds_order_without_retry(self):
        response = self.client.post(
            "/api/simulation/broadband/run",
            json={
                "scenario_id": "payment-timeout",
                "payment_ledger_result": "unknown",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["verification"]["status"], "UNKNOWN")
        self.assertEqual(result["order"]["status"], "on_hold")
        self.assertEqual(
            next(
                item["value"] for item in result["recovery_evidence"]
                if item["label"] == "Idempotency verification"
            ),
            "No additional charge attempt recorded",
        )
        self.assertFalse(any(
            event["event_type"] in ("payment_charge_attempted", "payment_charged")
            for event in result["timeline"]
        ))


if __name__ == "__main__":
    unittest.main()
