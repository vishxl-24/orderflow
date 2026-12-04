"""Recovery executor – simulates execution of specific recovery actions."""
from __future__ import annotations
from datetime import datetime
from typing import Any, Dict, Tuple


# ---------------------------------------------------------------------------
# Individual action executors
# Each returns (success: bool, result_message: str, metadata: dict)
# ---------------------------------------------------------------------------

def retry_api_call(context: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    """Generic API retry."""
    service = context.get("service", "unknown")
    attempt = context.get("attempt", 1)
    return True, f"API call to {service} succeeded on attempt {attempt}.", {
        "attempt": attempt,
        "response_time_ms": 180,
    }


def verify_payment_status(context: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    """Check simulated payment provider ledger."""
    order_number = context.get("order_number", "ORD-XXXX")
    status = context.get("simulated_payment_status", "confirmed")
    return (
        True,
        f"Payment verification complete for {order_number}. Status: {status}.",
        {"payment_status": status, "ledger_checked": True, "order_number": order_number},
    )


def reconcile_payment(context: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    """Mark payment as reconciled and advance order."""
    return (
        True,
        "Payment reconciled. Order marked as payment confirmed.",
        {"reconciled": True, "action": "payment_confirmed"},
    )


def bounded_retry_inventory(context: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    """Retry inventory check with bounded attempts."""
    max_retries = min(max(int(context.get("max_retries", 3)), 0), 5)
    if max_retries == 0:
        return False, "Inventory retry policy allows no attempts.", {
            "attempts": 0,
            "max_retries": max_retries,
        }
    attempt = min(2, max_retries)
    return True, f"Inventory check succeeded on attempt {attempt}/{max_retries}.", {
        "attempts": attempt,
        "max_retries": max_retries,
        "backoff_simulated": True,
    }


def reconcile_warehouse_event(context: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    """Check history before republishing a missing warehouse event."""
    if context.get("warehouse_event_exists"):
        return True, "Warehouse acknowledgement already exists; no event was republished.", {
            "event_replayed": False,
            "event_already_present": True,
            "queue": "warehouse.events",
        }
    return True, "Warehouse event replayed successfully. Order unblocked.", {
        "event_replayed": True,
        "queue": "warehouse.events",
    }


def escalate_sla_breach(context: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    """Create escalation record for SLA breach."""
    order_number = context.get("order_number", "ORD-XXXX")
    return (
        True,
        f"SLA breach escalated to operations team for {order_number}.",
        {
            "escalation_created": True,
            "escalation_team": "operations",
            "priority": "high",
            "order_number": order_number,
        },
    )


def request_customer_correction(context: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    """Prepare a customer correction request without changing customer data."""
    customer_email = context.get("customer_email", "customer@example.com")
    correction_type = context.get("correction_type", "address")
    return (
        True,
        f"Customer correction request prepared for {customer_email} ({correction_type}); submitted data was not changed.",
        {
            "notification_prepared": True,
            "correction_type": correction_type,
            "recipient": customer_email,
        },
    )


def reroute_inventory(context: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    """Reroute only when the simulated alternate warehouse confirms availability."""
    result = context.get("alternate_warehouse_result", "unknown")
    if result != "available":
        return False, "Alternate warehouse stock was not confirmed; the order was not rerouted.", {
            "alternate_warehouse_result": result,
            "rerouted": False,
        }
    return True, "Alternate warehouse confirmed stock and accepted the router reservation.", {
        "alternate_warehouse_result": result,
        "rerouted": True,
        "warehouse": "alternate",
    }


def retry_provisioning_activation(context: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    """Retry activation once and report only the configured simulator response."""
    result = context.get("provisioning_result", "unknown")
    if result != "active":
        return False, "Provisioning retry did not confirm an active service.", {
            "provisioning_result": result,
            "activation_confirmed": False,
            "attempts": 1,
        }
    return True, "Provisioning retry returned an active service response.", {
        "provisioning_result": result,
        "activation_confirmed": True,
        "attempts": 1,
    }


def rate_limit_backoff(context: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    """Apply backoff and retry rate-limited request."""
    retry_after = min(max(int(context.get("retry_after_seconds", 10)), 0), 300)
    service = context.get("service", "unknown")
    max_retries = min(max(int(context.get("max_retries", 3)), 0), 5)
    if max_retries == 0:
        return False, "Rate-limit policy allows no retry attempts.", {
            "retry_after_seconds": retry_after,
            "service": service,
            "retry_succeeded": False,
            "attempts": 0,
        }
    return True, f"Rate-limit backoff applied ({retry_after}s). Retry succeeded for {service}.", {
        "retry_after_seconds": retry_after,
        "service": service,
        "retry_succeeded": True,
        "attempts": 1,
        "max_retries": max_retries,
        "backoff_simulated": True,
    }


def duplicate_order_check(context: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    """Identify and flag the duplicate order."""
    original_order = context.get("original_order_number", "the original order")
    return (
        True,
        f"Duplicate submission was blocked; original order {original_order} remains unchanged.",
        {
            "original": original_order,
            "action_taken": "duplicate_blocked",
        },
    )


def escalate_unknown(context: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    """Escalate unknown failure to ops team."""
    incident_number = context.get("incident_number", "INC-XXXX")
    return (
        True,
        f"Unknown failure {incident_number} escalated to operations team.",
        {
            "escalated_to": "operations",
            "priority": "high",
            "incident_number": incident_number,
        },
    )


# ---------------------------------------------------------------------------
# Dispatch table
# ---------------------------------------------------------------------------

ACTION_EXECUTORS = {
    "retry_api_call": retry_api_call,
    "verify_payment_status": verify_payment_status,
    "reconcile_payment": reconcile_payment,
    "retry_with_backoff": bounded_retry_inventory,
    "bounded_retry_inventory": bounded_retry_inventory,
    "reconcile_warehouse_event": reconcile_warehouse_event,
    "escalate_sla_breach": escalate_sla_breach,
    "request_customer_correction": request_customer_correction,
    "reroute_inventory": reroute_inventory,
    "retry_provisioning_activation": retry_provisioning_activation,
    "rate_limit_backoff": rate_limit_backoff,
    "duplicate_order_check": duplicate_order_check,
    "escalate_unknown": escalate_unknown,
}


def execute_action(action_type: str, context: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    """Dispatch a known action; unknown actions must never become API retries."""
    executor = ACTION_EXECUTORS.get(action_type)
    if executor is None:
        return False, f"Unsupported recovery action: {action_type}.", {
            "unsupported_action": action_type,
        }
    return executor(context)
