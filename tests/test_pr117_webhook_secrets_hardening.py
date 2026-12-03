"""PR #117 tests: Production Secrets, Ops Token & Alert Webhook SSRF Hardening."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import socket
import threading
import unittest
from unittest.mock import patch

from ai_earn.observability import dispatch_alerts, validate_alert_webhook_url
from ai_earn.production_config import validate_cloud_production


def _base_cloud_prod_env() -> dict[str, str]:
    return {
        "AI_EARN_ENV": "production",
        "AI_EARN_LOG_LEVEL": "INFO",
        "AI_EARN_ALLOWED_HOSTS": "app.example.com",
        "AI_EARN_ALLOWED_ORIGINS": "https://app.example.com",
        "AI_EARN_STORAGE_BACKEND": "postgres",
        "AI_EARN_POSTGRES_DSN": "postgresql://ai_earn_app:prod_app_secret_val@pg.prod.internal:5432/ai_earn?sslmode=verify-full",
        "AI_EARN_POSTGRES_ADMIN_DSN": "postgresql://ai_earn_migrator:prod_admin_secret_val@pg.prod.internal:5432/ai_earn?sslmode=verify-full",
        "AI_EARN_ARTIFACT_BACKEND": "s3",
        "AI_EARN_S3_BUCKET": "ai-earn-prod-artifacts",
        "AI_EARN_S3_SSE": "aws:kms",
        "AI_EARN_S3_KMS_KEY_ID": "alias/ai-earn-prod-s3",
    }


class TestWebhookAndSecretsHardening(unittest.TestCase):
    def test_alert_webhook_ssrf_and_redirect_rejection(self) -> None:
        alerts = [{"id": "db_unavailable", "severity": "critical", "metric": "health.db_ok", "summary": "DB down"}]
        bad_urls = (
            "http://alerts.example.com/hook",
            "https://user:pass@alerts.example.com/hook",
            "https://localhost/hook",
            "https://127.0.0.1/hook",
            "https://169.254.169.254/latest/meta-data/",
            "https://10.0.0.1/hook",
            "https://172.16.0.5/hook",
            "https://192.168.1.10/hook",
            "https://[::1]/hook",
            "https://metadata.google.internal/computeMetadata/v1/",
            "https://service.local/hook",
        )
        for bad in bad_urls:
            with self.assertRaises(ValueError, msg=f"Expected rejection for {bad}"):
                validate_alert_webhook_url(bad, allow_insecure_http_for_test=False)
            res = dispatch_alerts(alerts, webhook_url=bad, allow_insecure_http_for_test=False)
            self.assertFalse(res["webhook_dispatched"])
            self.assertTrue(res["webhook_error"])

        # DNS resolution to private IP must also fail closed
        fake_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 443))]
        with patch("ai_earn.observability.socket.getaddrinfo", return_value=fake_dns):
            with self.assertRaises(ValueError):
                validate_alert_webhook_url("https://rebind.example.com/hook", allow_insecure_http_for_test=False)

        self.assertEqual(
            validate_alert_webhook_url("https://alerts.example.com/hook", allow_insecure_http_for_test=False),
            "https://alerts.example.com/hook",
        )

        # HTTP redirects must be refused by dispatch_alerts
        class _RedirectHandler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                self.send_response(302)
                self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
                self.end_headers()

            def log_message(self, _fmt: str, *_args: object) -> None:
                return

        srv = HTTPServer(("127.0.0.1", 0), _RedirectHandler)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            url = f"http://127.0.0.1:{srv.server_address[1]}/redirect"
            res = dispatch_alerts(alerts, webhook_url=url, allow_insecure_http_for_test=True)
            self.assertFalse(res["webhook_dispatched"])
            self.assertTrue(res["webhook_error"])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_cloud_production_validates_ops_token_and_alert_webhook(self) -> None:
        env_ok = {
            **_base_cloud_prod_env(),
            "AI_EARN_OPS_TOKEN": "ProdOpsTokenValue_AtLeast32CharactersLong_012345",
            "AI_EARN_ALERT_WEBHOOK_URL": "https://alerts.example.com/webhook",
        }
        res_ok = {c.id: c for c in validate_cloud_production(env_ok)}
        self.assertTrue(res_ok["secrets_hygiene"].passed, res_ok["secrets_hygiene"].detail)

        env_weak_ops = {**_base_cloud_prod_env(), "AI_EARN_OPS_TOKEN": "too-short"}
        res_weak_ops = {c.id: c for c in validate_cloud_production(env_weak_ops)}
        self.assertFalse(res_weak_ops["secrets_hygiene"].passed)
        self.assertIn("AI_EARN_OPS_TOKEN", res_weak_ops["secrets_hygiene"].detail)

        env_bad_webhook = {
            **_base_cloud_prod_env(),
            "AI_EARN_ALERT_WEBHOOK_URL": "https://169.254.169.254/latest/meta-data/",
        }
        res_bad_webhook = {c.id: c for c in validate_cloud_production(env_bad_webhook)}
        self.assertFalse(res_bad_webhook["secrets_hygiene"].passed)
        self.assertIn("AI_EARN_ALERT_WEBHOOK_URL", res_bad_webhook["secrets_hygiene"].detail)


if __name__ == "__main__":
    unittest.main()
