"""Meaningful diagnostics boundaries: no outbound default, no false verification."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from cryptography.fernet import Fernet

import database
import mailer
import readiness


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.environment = patch.dict(os.environ, {
            "STUDIO_STATE": str(self.root), "STUDIO_ENV": "development", "MAIL_MODE": "file",
            "STORAGE_DRIVER": "local", "BILLING_MODE": "sandbox",
        }, clear=True)
        self.environment.start()
        self.db = lambda: database.connect(self.root / "accounts.sqlite")
        readiness.init(self.db)
        with self.db() as connection:
            connection.execute("""CREATE TABLE render_workers(
                id TEXT PRIMARY KEY,hostname TEXT,pid BIGINT,started BIGINT,last_seen BIGINT,job_id TEXT)""")
            connection.execute("INSERT INTO render_workers VALUES(?,?,?,?,?,?)",
                               ("test-worker", "private-host", 11, readiness._now(), readiness._now(), ""))

    def tearDown(self):
        self.environment.stop()
        self.directory.cleanup()

    def configure_external(self):
        os.environ.update({
            "MAIL_MODE": "smtp", "SMTP_HOST": "smtp.example.invalid", "SMTP_PORT": "587",
            "SMTP_SECURITY": "starttls", "SMTP_USERNAME": "mail-secret-user",
            "SMTP_PASSWORD": "mail-secret-password", "MAIL_FROM": "robot@example.invalid",
            "STUDIO_SECRET_KEY": Fernet.generate_key().decode(),
            "BILLING_MODE": "stripe_test", "STRIPE_SECRET_KEY": "sk_test_privatecredential123",
            "STRIPE_WEBHOOK_SECRET": "whsec_privatecredential", "STRIPE_PRICE_CREATOR": "price_creator123",
            "STORAGE_DRIVER": "s3", "S3_BUCKET": "private-test-bucket",
            "AWS_ACCESS_KEY_ID": "private-access-key", "AWS_SECRET_ACCESS_KEY": "private-secret-key",
        })

    def configure_production(self):
        self.configure_external()
        os.environ.update({"STUDIO_ENV": "production", "PUBLIC_ORIGIN": "https://studio.example.invalid",
                           "SECURE_COOKIE": "1", "REQUIRE_EMAIL_VERIFICATION": "1",
                           "DATABASE_URL": "postgresql://studio:database-password@db.example.invalid/studio?sslmode=verify-full",
                           "BILLING_MODE": "disabled", "STORAGE_DRIVER": "local"})

    def tool_check(self, working=True):
        return readiness._check("renderer", "passed" if working else "failed",
                                "Render tool fixture.", "local_process")

    def mock_stripe(self, method, path):
        self.assertEqual(method, "GET")
        if path == "/v1/account":
            return {"id": "acct_123", "object": "account", "email": "private@example.invalid"}
        self.assertEqual(path, "/v1/prices/price_creator123")
        return {"id": "price_creator123", "object": "price", "livemode": False, "active": True,
                "type": "recurring", "recurring": {"interval": "month", "interval_count": 1, "usage_type": "licensed"}}

    def test_default_report_never_opens_external_services_or_writes_history(self):
        self.configure_external()
        with (patch("readiness.asset_store.client", side_effect=AssertionError("network forbidden")),
              patch("readiness.billing._stripe_request", side_effect=AssertionError("network forbidden")),
              patch("readiness.mailer.probe", side_effect=AssertionError("network forbidden")),
              patch("readiness._renderer_check", return_value=self.tool_check())):
            result = readiness.report(self.db, self.root)
        checks = {check["id"]: check for check in result["checks"]}
        for probe in ("mail", "stripe", "storage"):
            self.assertEqual(checks[probe]["status"], "configured")
            self.assertIsNone(checks[probe]["verified_at"])
        self.assertTrue(result["local_pilot_ready"])
        self.assertFalse(result["ready_for_pilot"])
        self.assertFalse(result["production_release_verified"])
        self.assertEqual(readiness.history(self.db), [])
        raw = json.dumps(result)
        for secret in ("mail-secret-user", "mail-secret-password", "sk_test_privatecredential123",
                       "whsec_privatecredential", "private-access-key", "private-secret-key", "smtp.example.invalid"):
            self.assertNotIn(secret, raw)

    def test_private_local_state_probe_cleans_up_and_does_not_touch_files(self):
        marker = self.root / "project.json"
        marker.write_text("keep me")
        before = set(self.root.iterdir())
        self.assertEqual(readiness._state_check(self.root)["status"], "passed")
        self.assertEqual(set(self.root.iterdir()), before)
        self.assertEqual(marker.read_text(), "keep me")
        missing = self.root / "missing"
        self.assertEqual(readiness._state_check(missing)["status"], "failed")
        self.assertFalse(missing.exists())

    def test_database_failure_is_sanitized(self):
        def broken():
            raise RuntimeError("postgresql://admin:supersecret@database.invalid")
        result = readiness._database_check(broken)
        self.assertEqual(result["status"], "failed")
        self.assertNotIn("supersecret", json.dumps(result))
        with self.assertRaises(RuntimeError) as failed_run:
            readiness.run(broken, self.root, "admin_123", "database")
        self.assertNotIn("supersecret", str(failed_run.exception))

    def test_real_local_database_and_heartbeat_are_observed(self):
        self.assertEqual(readiness._database_check(self.db)["status"], "passed")
        result = readiness._worker_check(self.db)
        self.assertEqual(result["healthy_workers"], 1)
        self.assertEqual(result["status"], "passed")
        self.assertNotIn("private-host", json.dumps(result))
        with self.db() as connection:
            connection.execute("UPDATE render_workers SET last_seen=0")
        self.assertEqual(readiness._worker_check(self.db)["status"], "failed")

    def test_renderer_requires_actual_tool_responses_and_speech(self):
        def binary(name):
            return "/usr/bin/" + name if name in {"ffmpeg", "ffprobe"} else None
        def process(argv, **kwargs):
            return subprocess.CompletedProcess(argv, 0, " ... flite A->A speech\n" if "-filters" in argv else "ffprobe 7", "")
        with patch("readiness.shutil.which", side_effect=binary), patch("readiness.subprocess.run", side_effect=process):
            good = readiness._renderer_check()
        self.assertEqual(good["status"], "passed")
        self.assertFalse(good["rendered_video_verified"])
        self.assertFalse(good["bengali_voice_verified"])
        with patch("readiness.shutil.which", side_effect=binary), patch("readiness.subprocess.run", return_value=subprocess.CompletedProcess([], 0, "other filters", "")):
            self.assertEqual(readiness._renderer_check()["status"], "failed")
        with patch("readiness.shutil.which", side_effect=binary), patch("readiness.subprocess.run", side_effect=subprocess.TimeoutExpired("ffmpeg", 6)):
            self.assertEqual(readiness._renderer_check()["status"], "failed")

    def test_explicit_s3_probe_only_calls_head_bucket(self):
        self.configure_external()
        client = MagicMock()
        client.head_bucket.return_value = {"ResponseMetadata": {"HTTPStatusCode": 200, "HTTPHeaders": {"secret": "provider-internal"}}}
        with patch("readiness.asset_store.client", return_value=client):
            result = readiness.run(self.db, self.root, "admin_123", "storage")
        client.head_bucket.assert_called_once_with(Bucket="private-test-bucket")
        self.assertEqual(len(client.mock_calls), 1)
        check = result["checks"][0]
        self.assertEqual(check["status"], "passed")
        self.assertFalse(check["archive_write_verified"])
        self.assertFalse(check["restore_verified"])
        self.assertNotIn("provider-internal", json.dumps(readiness.history(self.db)))

    def test_explicit_stripe_probe_only_gets_test_account_and_allowlisted_prices(self):
        self.configure_external()
        with patch("readiness.billing._stripe_request", side_effect=self.mock_stripe) as request:
            result = readiness.run(self.db, self.root, "admin_123", "stripe")
        self.assertEqual(request.call_count, 2)
        self.assertEqual(result["checks"][0]["status"], "passed")
        self.assertFalse(result["checks"][0]["payment_verified"])
        self.assertFalse(result["checks"][0]["webhook_delivery_verified"])
        self.assertNotIn("private@example.invalid", json.dumps(result))

    def test_stripe_live_key_and_live_price_cannot_pass(self):
        self.configure_external()
        os.environ["STRIPE_SECRET_KEY"] = "sk_live_sensitive123456"
        with patch("readiness.billing._stripe_request") as request:
            self.assertEqual(readiness._stripe_check(True)["status"], "not_configured")
            request.assert_not_called()
        os.environ["STRIPE_SECRET_KEY"] = "sk_test_privatecredential123"
        def live_price(method, path):
            result = self.mock_stripe(method, path)
            if path.startswith("/v1/prices"):
                result["livemode"] = True
            return result
        with patch("readiness.billing._stripe_request", side_effect=live_price):
            self.assertEqual(readiness._stripe_check(True)["status"], "failed")

    def test_smtp_probe_uses_tls_auth_noop_and_never_submits_a_message(self):
        self.configure_external()
        smtp = MagicMock()
        smtp.ehlo.return_value = (250, b"private-server-reply")
        smtp.noop.return_value = (250, b"private-server-reply")
        with patch("mailer.smtplib.SMTP", return_value=smtp) as connect:
            result = readiness.run(self.db, self.root, "admin_123", "mail")
        connect.assert_called_once()
        smtp.starttls.assert_called_once()
        smtp.login.assert_called_once_with("mail-secret-user", "mail-secret-password")
        smtp.noop.assert_called_once()
        for forbidden in ("sendmail", "send_message", "mail", "rcpt", "data"):
            getattr(smtp, forbidden).assert_not_called()
        self.assertEqual(result["checks"][0]["status"], "passed")
        self.assertFalse(result["checks"][0]["delivery_verified"])
        self.assertNotIn("private-server-reply", json.dumps(result))

    def test_all_provider_failures_hide_raw_errors_from_results_and_history(self):
        self.configure_external()
        secret = "SECRET123 https://user:password@remote.invalid/?token=PRIVATE"
        with (patch("readiness.asset_store.client", side_effect=RuntimeError(secret)),
              patch("readiness.billing._stripe_request", side_effect=RuntimeError(secret)),
              patch("readiness.mailer.probe", side_effect=RuntimeError(secret))):
            for probe in ("storage", "stripe", "mail"):
                result = readiness.run(self.db, self.root, "admin_123", probe)
                self.assertEqual(result["checks"][0]["status"], "failed")
                self.assertNotIn(secret, json.dumps(result))
        self.assertNotIn(secret, json.dumps(readiness.history(self.db)))
        with self.db() as connection:
            raw = " ".join(str(row) for row in connection.execute("SELECT result,fingerprints FROM verification_runs"))
        self.assertNotIn("SECRET123", raw)
        self.assertNotIn("mail-secret-password", raw)

    def test_fresh_probe_cache_expires_and_config_changes_invalidate_it(self):
        self.configure_external()
        client = MagicMock()
        client.head_bucket.return_value = {"ResponseMetadata": {"HTTPStatusCode": 200}}
        with patch("readiness.asset_store.client", return_value=client):
            readiness.run(self.db, self.root, "admin_123", "storage")
        with patch("readiness._renderer_check", return_value=self.tool_check()):
            report = readiness.report(self.db, self.root)
        storage = next(check for check in report["checks"] if check["id"] == "storage")
        self.assertTrue(storage["cached"])
        self.assertEqual(storage["status"], "passed")
        os.environ["AWS_SECRET_ACCESS_KEY"] = "rotated-secret"
        with patch("readiness._renderer_check", return_value=self.tool_check()):
            report = readiness.report(self.db, self.root)
        storage = next(check for check in report["checks"] if check["id"] == "storage")
        self.assertEqual(storage["status"], "stale")
        self.assertEqual(storage["stale_reason"], "configuration_changed")
        os.environ["AWS_SECRET_ACCESS_KEY"] = "private-secret-key"
        future = readiness._now() + readiness.VERIFY_TTL_SECONDS + 1
        with patch("readiness._now", return_value=future), patch("readiness._renderer_check", return_value=self.tool_check()):
            report = readiness.report(self.db, self.root)
            historical = readiness.history(self.db)
        storage = next(check for check in report["checks"] if check["id"] == "storage")
        self.assertEqual(storage["status"], "stale")
        self.assertEqual(storage["stale_reason"], "expired")
        self.assertEqual(historical[0]["checks"][0]["status"], "stale")

    def test_newer_failure_in_same_second_replaces_older_success(self):
        self.configure_external()
        at = readiness._now()
        client = MagicMock()
        client.head_bucket.return_value = {"ResponseMetadata": {"HTTPStatusCode": 200}}
        with patch("readiness._now", return_value=at), patch("readiness.asset_store.client", return_value=client):
            readiness.run(self.db, self.root, "admin_123", "storage")
            client.head_bucket.side_effect = RuntimeError("remote refused")
            readiness.run(self.db, self.root, "admin_123", "storage")
        with patch("readiness._renderer_check", return_value=self.tool_check()):
            report = readiness.report(self.db, self.root)
        storage = next(check for check in report["checks"] if check["id"] == "storage")
        self.assertEqual(storage["status"], "failed")
        self.assertEqual(len(readiness.history(self.db)), 2)

    def test_oauth_configuration_never_claims_account_or_publish_verification(self):
        os.environ.update({"YOUTUBE_CLIENT_ID": "private-client", "YOUTUBE_CLIENT_SECRET": "private-secret",
                           "SOCIAL_TOKEN_KEY": Fernet.generate_key().decode(), "ENABLE_LIVE_PUBLISH": "1"})
        result = readiness._oauth_check()
        self.assertEqual(result["status"], "configured")
        self.assertEqual(result["configured_provider_count"], 1)
        self.assertFalse(result["publishing_verified"])
        self.assertFalse(result["account_authorization_verified"])
        self.assertFalse(result["token_refresh_verified"])
        self.assertNotIn("private-client", json.dumps(result))
        self.assertNotIn("private-secret", json.dumps(result))

    def test_invalid_probe_and_actor_do_not_create_history_or_network_requests(self):
        with patch("readiness.asset_store.client") as client:
            with self.assertRaises(ValueError):
                readiness.run(self.db, self.root, "admin_123", "https://remote.invalid")
            with self.assertRaises(ValueError):
                readiness.run(self.db, self.root, "admin@example.invalid", "storage")
            client.assert_not_called()
        self.assertEqual(readiness.history(self.db), [])

    def test_production_guard_is_explicit_and_all_errors_are_sanitized(self):
        readiness.assert_startup(self.root)
        self.assertTrue(readiness.validate_config(self.root))
        os.environ["STUDIO_ENV"] = "production"
        os.environ["PUBLIC_ORIGIN"] = "https://admin:origin-secret@example.invalid/path"
        with self.assertRaises(ValueError) as rejection:
            readiness.assert_startup(self.root)
        self.assertNotIn("origin-secret", str(rejection.exception))
        codes = {issue["code"] for issue in readiness.validate_config(self.root)}
        self.assertTrue({"public_origin", "secure_cookie", "email_verification", "secret_key", "mail_mode", "database_backend", "sandbox_billing"}.issubset(codes))

    def test_valid_production_config_does_not_probe_or_claim_deployed(self):
        self.configure_production()
        with (patch("readiness.asset_store.client", side_effect=AssertionError("network forbidden")),
              patch("readiness.billing._stripe_request", side_effect=AssertionError("network forbidden")),
              patch("readiness.mailer.probe", side_effect=AssertionError("network forbidden"))):
            readiness.assert_startup(self.root)
            self.assertEqual(readiness.validate_config(self.root), [])
            check = readiness._production_check(self.root)
        self.assertEqual(check["status"], "configured")
        self.assertTrue(check["production_config_valid"])
        self.assertIsNone(check["verified_at"])

    def test_production_origin_rejects_path_credentials_and_malformed_values(self):
        self.configure_production()
        for origin in ("http://studio.example.invalid", "https://studio.example.invalid/",
                       "https://studio.example.invalid/app", "https://user:secret@example.invalid",
                       "https://studio.example.invalid?next=x", "https://studio.example.invalid#fragment",
                       "https://studio.example.invalid:bad", "https://studio.example.invalid\n",
                       "https://@studio.example.invalid", "https://example.invalid\\bad", "https://*"):
            os.environ["PUBLIC_ORIGIN"] = origin
            self.assertIn("public_origin", {issue["code"] for issue in readiness.validate_config(self.root)})

    def test_remote_postgres_must_verify_cert_and_hostname(self):
        self.configure_production()
        for suffix in ("", "?sslmode=require", "?sslmode=verify-ca", "?sslmode=verify-full&sslmode=disable"):
            os.environ["DATABASE_URL"] = "postgresql://studio:secret@db.example.invalid/studio" + suffix
            self.assertIn("database_tls", {issue["code"] for issue in readiness.validate_config(self.root)})
        os.environ["DATABASE_URL"] = "postgresql://studio@localhost/studio?host=db.example.invalid"
        self.assertIn("database_host_override", {issue["code"] for issue in readiness.validate_config(self.root)})
        os.environ["DATABASE_URL"] = "postgresql://studio@localhost/studio"
        self.assertNotIn("database_tls", {issue["code"] for issue in readiness.validate_config(self.root)})

    def test_production_rejects_plaintext_smtp_and_invalid_key(self):
        self.configure_production()
        os.environ.update({"SMTP_SECURITY": "none", "STUDIO_SECRET_KEY": "not-a-fernet-secret"})
        codes = {issue["code"] for issue in readiness.validate_config(self.root)}
        self.assertIn("smtp_tls", codes)
        self.assertIn("secret_key", codes)
        with self.assertRaises(ValueError):
            readiness.assert_startup(self.root)

    def test_doctor_on_fresh_state_creates_no_database_or_key(self):
        fresh = self.root / "not-created"
        environment = dict(os.environ, STUDIO_STATE=str(fresh))
        result = subprocess.run([sys.executable, str(Path(__file__).parent / "scripts" / "doctor.py"), "--json"],
                                env=environment, capture_output=True, text=True, timeout=35)
        self.assertEqual(result.returncode, 1)
        report = json.loads(result.stdout)
        self.assertFalse(report["network_requested"])
        self.assertFalse(report["ready_for_pilot"])
        self.assertFalse(fresh.exists())

    def test_selected_invalid_mode_cannot_claim_pilot_ready(self):
        os.environ["BILLING_MODE"] = "invalid"
        with patch("readiness._renderer_check", return_value=self.tool_check()):
            result = readiness.report(self.db, self.root)
        self.assertTrue(result["local_pilot_ready"])
        self.assertFalse(result["ready_for_pilot"])


if __name__ == "__main__":
    unittest.main()
