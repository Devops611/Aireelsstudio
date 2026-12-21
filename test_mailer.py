"""No external mail is sent by these tests; all SMTP clients are synthetic."""
import concurrent.futures
import json
import os
import ssl
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from cryptography.fernet import Fernet

import database
import mailer


class MailerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {"DATABASE_URL": "", "MAIL_MODE": "file",
            "STUDIO_ENV": "development", "STUDIO_SECRET_KEY": "", "SMTP_HOST": "",
            "SMTP_PORT": "587", "SMTP_SECURITY": "starttls", "SMTP_USERNAME": "",
            "SMTP_PASSWORD": "", "MAIL_FROM": ""})
        self.env.start()
        self.db = lambda: database.connect(self.root / "accounts.sqlite")
        mailer.init(self.db)
        database.configure(self.db)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def queue(self):
        with self.db() as c:
            return mailer.enqueue(c, self.root, "alice@example.test", "Account link", "Private token token-123")

    def smtp_env(self, security="starttls"):
        return patch.dict(os.environ, {"MAIL_MODE": "smtp", "SMTP_HOST": "smtp.example.test",
            "SMTP_SECURITY": security, "SMTP_PORT": "465" if security == "ssl" else "587",
            "SMTP_USERNAME": "private-user", "SMTP_PASSWORD": "private-password",
            "MAIL_FROM": "studio@example.test"})

    def smtp_client(self):
        client = MagicMock()
        client.ehlo.return_value = (250, b"ready")
        client.starttls.return_value = (220, b"ready")
        client.noop.return_value = (250, b"ready")
        return client

    def test_encrypted_transactional_outbox_and_private_file_sink(self):
        mid = self.queue()
        with self.db() as c:
            payload, status = c.execute("SELECT payload,status FROM mail_outbox WHERE id=?", (mid,)).fetchone()
        self.assertNotIn("token-123", payload)
        self.assertNotIn("alice@example.test", payload)
        self.assertEqual(status, "queued")
        self.assertEqual((self.root / "mail-secret.key").stat().st_mode & 0o777, 0o600)
        self.assertTrue(mailer.run_one(self.db, self.root))
        path = self.root / "mail-outbox" / (mid + ".json")
        data = json.loads(path.read_text())
        self.assertEqual(data["to"], "alice@example.test")
        self.assertIn("token-123", data["text"])
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
        self.assertFalse(mailer.run_one(self.db, self.root))
        before = path.stat().st_mtime_ns
        mailer._file_delivery(self.root, mid, data)
        self.assertEqual(path.stat().st_mtime_ns, before)

    def test_enqueue_rollback_does_not_send_or_leave_an_outbox_row(self):
        with self.assertRaises(RuntimeError):
            with self.db() as c:
                mailer.enqueue(c, self.root, "alice@example.test", "Subject", "Body")
                raise RuntimeError("rollback")
        with self.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM mail_outbox").fetchone()[0], 0)
        self.assertFalse((self.root / "mail-outbox").exists())

    def test_concurrent_workers_deliver_one_claim(self):
        self.queue()
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda _: mailer.run_one(self.db, self.root), range(6)))
        self.assertEqual(results.count(True), 1)
        self.assertEqual(len(list((self.root / "mail-outbox").glob("*.json"))), 1)

    def test_expired_lease_recovered_and_stale_worker_fenced(self):
        mid = self.queue()
        first = mailer._claim(self.db)
        with self.db() as c:
            c.execute("UPDATE mail_outbox SET lease_until=0 WHERE id=?", (mid,))
        second = mailer._claim(self.db)
        self.assertNotEqual(first["lease"], second["lease"])
        self.assertFalse(mailer._finish(self.db, first, True))
        self.assertTrue(mailer._finish(self.db, second, True))
        with self.db() as c:
            self.assertEqual(c.execute("SELECT status,attempts FROM mail_outbox WHERE id=?", (mid,)).fetchone(), ("sent", 2))

    def test_retries_are_bounded_and_error_details_redacted(self):
        mid = self.queue()
        with patch.object(mailer, "_deliver", side_effect=RuntimeError("token-123 alice@example.test private-password")):
            for attempt in range(1, mailer.MAX_ATTEMPTS + 1):
                self.assertTrue(mailer.run_one(self.db, self.root))
                with self.db() as c:
                    row = c.execute("SELECT status,attempts,error,due FROM mail_outbox WHERE id=?", (mid,)).fetchone()
                    self.assertEqual(row[1], attempt)
                    self.assertNotIn("token-123", row[2])
                    self.assertNotIn("private-password", row[2])
                    self.assertGreater(row[3], time.time())
                    c.execute("UPDATE mail_outbox SET due=0 WHERE id=?", (mid,))
        self.assertEqual(row[0], "failed")
        self.assertFalse(mailer.run_one(self.db, self.root))

    def test_last_crashed_attempt_becomes_failed(self):
        mid = self.queue()
        with self.db() as c:
            c.execute("UPDATE mail_outbox SET status='sending',attempts=max_attempts,lease_until=0 WHERE id=?", (mid,))
        self.assertFalse(mailer.run_one(self.db, self.root))
        with self.db() as c:
            self.assertEqual(c.execute("SELECT status FROM mail_outbox WHERE id=?", (mid,)).fetchone()[0], "failed")

    def test_atomic_key_creation_uses_one_complete_key_for_all_workers(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            ciphers = list(pool.map(lambda _: mailer._cipher(self.root), range(16)))
        token = ciphers[0].encrypt(b"shared")
        self.assertTrue(all(cipher.decrypt(token) == b"shared" for cipher in ciphers))
        self.assertEqual(len((self.root / "mail-secret.key").read_bytes()), 44)

    def test_insecure_local_key_or_symlink_is_rejected(self):
        key = self.root / "mail-secret.key"
        key.write_bytes(Fernet.generate_key())
        key.chmod(0o644)
        with self.assertRaises(ValueError):
            self.queue()
        key.unlink()
        target = self.root / "other"
        target.write_bytes(Fernet.generate_key())
        target.chmod(0o600)
        key.symlink_to(target)
        with self.assertRaises(OSError):
            self.queue()

    def test_header_injection_is_rejected(self):
        with self.db() as c:
            with self.assertRaises(ValueError):
                mailer.enqueue(c, self.root, "alice@example.test\r\nBcc:other@test", "Subject", "Body")
            with self.assertRaises(ValueError):
                mailer.enqueue(c, self.root, "alice@example.test", "Subject\r\nBcc:other@test", "Body")

    def test_production_requires_explicit_key_and_smtp(self):
        with patch.dict(os.environ, {"STUDIO_ENV": "production"}):
            report = mailer.check_configuration(self.root)
            self.assertFalse(report["configured"])
            self.assertIn("Production requires SMTP delivery.", report["errors"])
            self.assertIn("Production requires STUDIO_SECRET_KEY.", report["errors"])
            with self.assertRaises(ValueError):
                self.queue()
            with self.smtp_env(), patch.dict(os.environ, {"STUDIO_SECRET_KEY": Fernet.generate_key().decode()}):
                self.assertTrue(mailer.check_configuration(self.root)["configured"])
                with patch.dict(os.environ, {"SMTP_SECURITY": "plain"}):
                    self.assertFalse(mailer.check_configuration(self.root)["configured"])

    def test_smtp_starttls_validates_certificates_before_authentication(self):
        client = self.smtp_client()
        with self.smtp_env(), patch.object(mailer.smtplib, "SMTP", return_value=client) as constructor:
            mid = self.queue()
            self.assertTrue(mailer.run_one(self.db, self.root))
        context = client.starttls.call_args.kwargs["context"]
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        operations = [call[0] for call in client.mock_calls]
        self.assertEqual(operations[:4], ["ehlo", "starttls", "ehlo", "login"])
        client.send_message.assert_called_once()
        self.assertIn(mid, str(client.send_message.call_args.args[0]["Message-ID"]))
        self.assertEqual(constructor.call_args.kwargs["timeout"], 20)

    def test_probe_is_read_only_and_uses_implicit_tls(self):
        client = self.smtp_client()
        with self.smtp_env("ssl"), patch.object(mailer.smtplib, "SMTP_SSL", return_value=client) as constructor:
            result = mailer.probe(self.root)
        self.assertEqual(result["status"], "passed")
        context = constructor.call_args.kwargs["context"]
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        client.noop.assert_called_once()
        client.send_message.assert_not_called()
        client.sendmail.assert_not_called()
        client.mail.assert_not_called()
        client.rcpt.assert_not_called()
        client.data.assert_not_called()
        self.assertNotIn("private-user", json.dumps(result))

    def test_failed_tls_does_not_authenticate_or_send_and_probe_is_redacted(self):
        client = self.smtp_client()
        client.starttls.side_effect = ssl.SSLError("secret smtp.example.test private-password")
        with self.smtp_env(), patch.object(mailer.smtplib, "SMTP", return_value=client):
            result = mailer.probe(self.root)
        self.assertEqual(result["status"], "failed")
        self.assertNotIn("private-password", json.dumps(result))
        client.login.assert_not_called()
        client.send_message.assert_not_called()

    def test_failed_greeting_is_not_accepted(self):
        client = self.smtp_client()
        client.ehlo.return_value = (550, b"refused")
        with self.smtp_env(), patch.object(mailer.smtplib, "SMTP", return_value=client):
            result = mailer.probe(self.root)
        self.assertEqual(result["status"], "failed")
        client.starttls.assert_not_called()
        client.login.assert_not_called()

    def test_network_delivery_does_not_hold_database_write_lock(self):
        self.queue()
        def delivery(*_):
            # A second transaction succeeds while the external delivery occurs.
            with self.db() as c:
                c.execute("BEGIN IMMEDIATE")
                c.execute("UPDATE mail_outbox SET updated=updated+1")
        with patch.object(mailer, "_deliver", side_effect=delivery):
            self.assertTrue(mailer.run_one(self.db, self.root))


if __name__ == "__main__":
    unittest.main()
