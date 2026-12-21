"""Deterministic regressions for password rotation versus session issuance."""
import hashlib
import json
import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import account_security
import gateway
import mailer
import workspaces


class LoginRotationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {"DATABASE_URL": "", "STUDIO_ENV": "development",
            "MAIL_MODE": "file", "STUDIO_SECRET_KEY": "", "REQUIRE_EMAIL_VERIFICATION": "0",
            "PUBLIC_ORIGIN": "http://127.0.0.1:8000"})
        self.env.start()
        self.db_patch = patch.object(gateway, "DB", self.root / "accounts.sqlite")
        self.db_patch.start()
        gateway.init()
        self.uid = gateway.register("alice@example.test", "old-password-123")

    def tearDown(self):
        self.db_patch.stop()
        self.env.stop()
        self.tmp.cleanup()

    def recovery_token(self):
        with patch.object(account_security, "RESET_MIN_SECONDS", 0):
            account_security.request_reset(gateway.db, "alice@example.test", self.root)
        mailer.run_one(gateway.db, self.root)
        data = json.loads(next((self.root / "mail-outbox").glob("*.json")).read_text())
        return re.search(r"token=([A-Za-z0-9_-]+)", data["text"])[1]

    def count_sessions(self):
        with gateway.db() as c:
            return c.execute("SELECT COUNT(*) FROM sessions WHERE uid=?", (self.uid,)).fetchone()[0]

    def test_recovery_after_old_credentials_validated_cannot_mint_session(self):
        old_session = gateway.session(self.uid)
        token = self.recovery_token()
        validate = gateway._credential_snapshot
        def reset_after_validation(email, password):
            snapshot = validate(email, password)
            account_security.reset_password(gateway.db, token, "new-password-456")
            return snapshot
        with patch.object(gateway, "_credential_snapshot", side_effect=reset_after_validation):
            with self.assertRaisesRegex(ValueError, "Invalid credentials"):
                gateway.authenticate_session("alice@example.test", "old-password-123")
        self.assertEqual(self.count_sessions(), 0)
        self.assertIsNone(gateway.lookup(old_session))
        uid, new_session = gateway.authenticate_session("alice@example.test", "new-password-456")
        self.assertEqual(uid, self.uid)
        self.assertEqual(gateway.lookup(new_session), self.uid)

    def test_password_change_after_validation_cannot_mint_old_session(self):
        old_session = gateway.session(self.uid)
        validate = gateway._credential_snapshot
        def change_after_validation(email, password):
            snapshot = validate(email, password)
            account_security.change_password(gateway.db, self.uid, "old-password-123", "new-password-456")
            return snapshot
        with patch.object(gateway, "_credential_snapshot", side_effect=change_after_validation):
            with self.assertRaisesRegex(ValueError, "Invalid credentials"):
                gateway.authenticate_session("alice@example.test", "old-password-123")
        self.assertEqual(self.count_sessions(), 0)
        self.assertIsNone(gateway.lookup(old_session))

    def test_hashing_is_outside_the_write_lock_and_expired_sessions_are_pruned(self):
        digest = gateway.digest
        def hash_with_independent_write(password, salt):
            with gateway.db() as c:
                c.execute("BEGIN IMMEDIATE")
                c.execute("INSERT INTO sessions VALUES(?,?,?)", ("expired-session", self.uid, int(time.time()) - 1))
            return digest(password, salt)
        with patch.object(gateway, "digest", side_effect=hash_with_independent_write):
            uid, raw = gateway.authenticate_session(" ALICE@EXAMPLE.TEST ", "old-password-123")
        self.assertEqual(uid, self.uid)
        self.assertEqual(self.count_sessions(), 1)
        with gateway.db() as c:
            stored = c.execute("SELECT token FROM sessions").fetchone()[0]
        self.assertNotEqual(stored, raw)
        self.assertEqual(stored, hashlib.sha256(raw.encode()).hexdigest())

    def test_invalid_credentials_never_issue_a_session(self):
        with self.assertRaisesRegex(ValueError, "Invalid credentials"):
            gateway.authenticate_session("alice@example.test", "wrong-password-123")
        with self.assertRaisesRegex(ValueError, "Invalid credentials"):
            gateway.authenticate_session("missing@example.test", "old-password-123")
        self.assertEqual(self.count_sessions(), 0)

    def test_revoked_account_session_cannot_create_a_workspace(self):
        uid, raw = gateway.authenticate_session("alice@example.test", "old-password-123")
        protected = account_security.session_db(gateway.db, uid, hashlib.sha256(raw.encode()).hexdigest())
        account_security.change_password(gateway.db, uid, "old-password-123", "new-password-456")
        with self.assertRaisesRegex(PermissionError, "expired or revoked"):
            workspaces.create(protected, uid, "Unauthorized workspace")
        with gateway.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM studio_workspaces WHERE kind='team'").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
