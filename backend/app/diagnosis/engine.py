"""Diagnosis engine – applies deterministic rules to produce a structured DiagnosisResult."""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from app.diagnosis.rules import find_rule, RULES
from app.recovery.action_safety import action_safety


@dataclass
class DiagnosisResult:
    failure_category: str
    root_cause: str
    evidence: Dict[str, Any]
    severity: str
    risk_level: str
    recommended_action: str
    recovery_policy: str
    confidence: Optional[float]
    explanation: str
    rule_id: Optional[str] = None
    cause_status: str = "probable"
    affected_dependency: str = ""
    action_safety: Dict[str, Any] = field(default_factory=dict)


class DiagnosisEngine:
    """
    Applies a deterministic rule set to classify incidents and recommend
    recovery actions. When a rule matches, an optional Gemini enrichment
    can be called but the structured fields are always rule-driven.
    """

    def diagnose(
        self,
        incident_data: Dict[str, Any],
        order_events: List[Dict[str, Any]],
        service_health: Dict[str, Any],
    ) -> DiagnosisResult:
        """
        Parameters
        ----------
        incident_data : dict  – keys: failure_type, service, http_status_code, error_message, evidence
        order_events  : list  – recent OrderEvent dicts for context
        service_health: dict  – service_name → {status, error_rate, response_time_ms}

        Returns
        -------
        DiagnosisResult
        """
        failure_type: str = incident_data.get("failure_type", "unknown")
        service: str = incident_data.get("service", "oms")
        http_status: Optional[int] = incident_data.get("http_status_code")
        existing_evidence: Dict[str, Any] = incident_data.get("evidence", {})

        rule = find_rule(failure_type, service, http_status)

        # Build evidence from events + service health
        evidence = dict(existing_evidence)
        evidence["events_analysed"] = len(order_events)
        evidence["failure_events"] = [
            {
                "event_type": e.get("event_type"),
                "stage": e.get("stage"),
                "service": e.get("service"),
                "status": e.get("status"),
                "http_status": e.get("http_status"),
            }
            for e in order_events
            if e.get("status") == "failure"
        ]

        svc_health = service_health.get(service, {})
        if svc_health:
            evidence["service_health"] = {
                "status": svc_health.get("status", "unknown"),
                "error_rate": svc_health.get("error_rate", 0.0),
                "response_time_ms": svc_health.get("response_time_ms", 0),
            }

        if http_status:
            evidence["http_status_observed"] = http_status

        if rule is None:
            return DiagnosisResult(
                failure_category="technical",
                root_cause="Unable to determine root cause — no rule matched.",
                evidence=evidence,
                severity="high",
                risk_level="high",
                recommended_action="escalate_unknown",
                recovery_policy="manual_escalation",
                confidence=None,
                explanation="No diagnosis rule matched this failure signature. Manual investigation required.",
                rule_id=None,
                cause_status="unknown",
                affected_dependency=service,
                action_safety=action_safety("escalate_unknown"),
            )

        # Health degradation is contradictory evidence, not proof of the diagnosed cause.
        confidence = rule["confidence"]
        if svc_health.get("status") == "degraded":
            confidence = max(confidence - 0.05, 0.0) if confidence is not None else None
        elif svc_health.get("status") == "offline":
            confidence = max(confidence - 0.10, 0.0) if confidence is not None else None
        if svc_health.get("error_rate", 0.0) > 0.5:
            confidence = max(confidence - 0.05, 0.0) if confidence is not None else None

        return DiagnosisResult(
            failure_category=rule["failure_category"],
            root_cause=rule["root_cause"],
            evidence=evidence,
            severity=rule["severity"],
            risk_level=rule["risk_level"],
            recommended_action=rule["recommended_action"],
            recovery_policy=rule["recovery_policy"],
            confidence=round(confidence, 4) if confidence is not None else None,
            explanation=rule["explanation"],
            rule_id=rule.get("id"),
            cause_status="unknown" if rule.get("id") == "R008" else "probable",
            affected_dependency=service,
            action_safety=action_safety(rule["recommended_action"]),
        )
