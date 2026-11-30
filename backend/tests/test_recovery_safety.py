import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.main as main
from app.database import Base, get_db
from app.models import Order, OrderEvent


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
            409,
        )

        first = self.client.post(f"/api/recovery/evaluate/{incident_id}").json()
        second = self.client.post(f"/api/recovery/evaluate/{incident_id}").json()
        self.assertEqual(first["decision"], "conditional")
        self.assertEqual(first["recovery_action"]["id"], second["recovery_action"]["id"])

        executed = self.client.post(f"/api/recovery/execute/{incident_id}")
        self.assertEqual(executed.status_code, 200, executed.text)
        self.assertEqual(executed.json()["metadata"]["payment_status"], "confirmed")
        verified = self.client.post(f"/api/recovery/verify/{incident_id}")
        self.assertTrue(verified.json()["success"], verified.text)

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
        self.assertEqual(self.client.get("/api/dashboard/metrics").json()["recovery_success_rate"], 1.0)

    def test_inventory_retry_and_existing_warehouse_event_are_verified(self):
        inventory_order = self.create_order("inventory")
        inventory_incident = self.inject(inventory_order["id"], "api_error", "inventory", 503)
        incident_id = inventory_incident["id"]
        evaluated = self.client.post(f"/api/recovery/evaluate/{incident_id}").json()
        self.assertEqual(evaluated["decision"], "auto_recover")
        self.assertEqual(self.client.post(f"/api/recovery/execute/{incident_id}").status_code, 200)
        self.assertTrue(self.client.post(f"/api/recovery/verify/{incident_id}").json()["success"])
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
        self.assertTrue(self.client.post(f"/api/recovery/verify/{mid}").json()["success"])
        replayed_events = self.client.get(f"/api/orders/{missing_event_order['id']}/timeline").json()
        self.assertTrue(any(event["event_type"] == "warehouse_event_republished" for event in replayed_events))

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
        self.assertEqual(self.client.get(f"/api/incidents/{incident_id}").json()["status"], "escalated")
        self.assertEqual(self.client.post(f"/api/approvals/{approval_id}/approve").status_code, 409)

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
        self.assertEqual(self.client.post(f"/api/recovery/execute/{iid}").status_code, 200)
        unverified = self.client.post(f"/api/recovery/verify/{iid}").json()
        self.assertFalse(unverified["success"])
        self.assertEqual(unverified["incident_status"], "escalated")
        self.assertEqual(self.client.get(f"/api/orders/{order['id']}").json()["current_stage"], "payment")
        actions = self.client.get(f"/api/recovery/{iid}/actions").json()
        self.assertEqual(actions[0]["action_type"], "verify_payment_status")
        self.assertEqual(actions[0]["metadata"]["payment_status"], "not_found")

        rate_order = self.create_order()
        rate_incident = self.inject(rate_order["id"], "rate_limit", "payment", 429, 42)
        rid = rate_incident["id"]
        self.client.post(f"/api/recovery/evaluate/{rid}")
        self.assertEqual(self.client.post(f"/api/recovery/execute/{rid}").status_code, 200)
        self.assertTrue(self.client.post(f"/api/recovery/verify/{rid}").json()["success"])
        rate_action = self.client.get(f"/api/recovery/{rid}/actions").json()[0]
        self.assertEqual(rate_action["metadata"]["retry_after_seconds"], 42)
        self.assertLessEqual(rate_action["metadata"]["attempts"], rate_action["max_retries"])

    def test_repeated_failure_injection_reuses_open_incident(self):
        order = self.create_order()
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
        self.assertEqual(orders[0]["status"], "on_hold")
        self.assertTrue(incidents[0]["evidence"]["duplicate_creation_blocked"])

    def test_sla_scan_detects_stuck_orders_without_duplicate_incidents(self):
        order = self.create_order("inventory")
        db = self.session_factory()
        row = db.query(Order).filter_by(id=order["id"]).first()
        row.updated_at = datetime.utcnow() - timedelta(minutes=90)
        db.commit()
        db.close()

        detected = self.client.post("/api/simulation/detect-sla").json()
        self.assertEqual(detected["detected"], 1)
        self.assertEqual(detected["incidents"][0]["failure_type"], "order_delay")
        self.assertEqual(detected["incidents"][0]["status"], "open")
        self.assertEqual(self.client.post("/api/simulation/detect-sla").json()["detected"], 0)
        self.assertEqual(self.client.get(f"/api/orders/{order['id']}").json()["status"], "on_hold")


if __name__ == "__main__":
    unittest.main()
