import os
import unittest
from unittest.mock import Mock, patch

import requests

from app.diagnosis.gemini import enrich_explanation


class GeminiEnrichmentTests(unittest.TestCase):
    def test_missing_key_returns_deterministic_explanation_without_request(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}), patch(
            "app.diagnosis.gemini.requests.post"
        ) as post:
            explanation, generated = enrich_explanation(
                fallback="Rule explanation.",
                service="payment",
                failure_type="timeout",
                http_status=504,
                root_cause="Payment response timed out.",
                recommended_action="verify_payment_status",
            )

        self.assertEqual(explanation, "Rule explanation.")
        self.assertFalse(generated)
        post.assert_not_called()

    def test_api_unavailable_returns_deterministic_explanation(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), patch(
            "app.diagnosis.gemini.requests.post",
            side_effect=requests.Timeout("request failed"),
        ), self.assertLogs("app.diagnosis.gemini", level="WARNING") as logs:
            explanation, generated = enrich_explanation(
                fallback="Rule explanation.",
                service="payment",
                failure_type="timeout",
                http_status=504,
                root_cause="Payment response timed out.",
                recommended_action="verify_payment_status",
            )

        self.assertEqual(explanation, "Rule explanation.")
        self.assertFalse(generated)
        self.assertNotIn("test-key", "\n".join(logs.output))

    def test_gemini_output_is_non_authoritative_and_request_is_stateless(self):
        response = Mock()
        response.json.return_value = {"output_text": "Clear explanation."}
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), patch(
            "app.diagnosis.gemini.requests.post",
            return_value=response,
        ) as post:
            explanation, generated = enrich_explanation(
                fallback="Rule explanation.",
                service="payment",
                failure_type="timeout",
                http_status=504,
                root_cause="Payment response timed out.",
                recommended_action="verify_payment_status",
            )

        self.assertEqual(explanation, "Clear explanation.")
        self.assertTrue(generated)
        request = post.call_args.kwargs
        self.assertEqual(request["headers"]["x-goog-api-key"], "test-key")
        self.assertNotIn("test-key", post.call_args.args[0])
        self.assertFalse(request["json"]["store"])
        self.assertEqual(request["timeout"], 12)
