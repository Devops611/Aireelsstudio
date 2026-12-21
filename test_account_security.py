"""Account security integration tests use SQLite and a private local mail sink."""
import concurrent.futures
import hashlib
import json
import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import account_security as security
import database
import mailer


class AccountSecurityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {"DATABASE_URL": "", "MAIL_MODE": "file",
            "STUDIO_ENV": "development", "STUDIO_SECRET_KEY": "", "REQUIRE_EMAIL_VERIFICATION": "0",
            "PUBLIC_ORIGIN": "http://127.0.0.1:8000"})
        self.env.start()
        self.delay = patch.object(security, "RESET_MIN_SECONDS", 0)
        self.delay.start()
        self.db = lambda: database.connect(self.root / "accounts.sqlite")
        with self.db() as c:
            c.executescript("""CREATE TABLE users(id TEXT PRIMARY KEY,email TEXT UNIQUE,salt TEXT,password TEXT);
                CREATE TABLE sessions(token TEXT PRIMARY KEY,uid TEXT,expires INTEGER);""")
            salt = "12" * 16
            c.execute("INSERT INTO users VALUES(?,?,?,?)",
                      ("alice", "alice@example.test", salt, security.password_digest("old-password-123", salt)))
        database.configure(self.db)
        security.init(self.db)

    def tearDown(self):
        self.delay.stop()
        self.env.stop()
        self.tmp.cleanup()

    def get_token(self, purpose="reset"):
        if purpose == "verify":
            response = security.request_verification(self.db, "alice", self.root)
        else:
            response = security.request_reset(self.db, "alice@example.test", self.root)
        self.assertNotIn("token", response)
        with self.db() as c:
            mid = c.execute("SELECT mail_id FROM account_tokens WHERE uid=? AND purpose=? AND consumed=0",
                            ("alice", purpose)).fetchone()[0]
        self.assertTrue(mailer.run_one(self.db, self.root))
        message = json.loads((self.root / "mail-outbox" / (mid + ".json")).read_text())
        return re.search(r"/account/(?:verify|reset)\?token=([A-Za-z0-9_-]+)", message["text"])[1]

    def sessions(self):
        with self.db() as c:
            for i in range(3):
                c.execute("INSERT INTO sessions VALUES(?,?,?)", (hashlib.sha256(str(i).encode()).hexdigest(), "alice", int(time.time()) + 600))

    def test_existing_account_defaults_unverified_without_schema_changes(self):
        self.assertFalse(security.is_verified(self.db, "alice"))
        status = security.status(self.db, "alice")
        self.assertFalse(status["email_verified"])
        self.assertFalse(status["verification_required"])
        with self.db() as c:
            security.ensure_account(c, "alice")
            security.ensure_account(c, "alice")
            self.assertEqual(c.execute("SELECT COUNT(*) FROM account_security").fetchone()[0], 1)
            self.assertEqual(len(c.execute("SELECT * FROM users").fetchone()), 4)
        with patch.dict(os.environ, {"REQUIRE_EMAIL_VERIFICATION": "1"}):
            self.assertTrue(security.required_verification())

    def test_verification_is_one_use_and_hash_only_in_database(self):
        token = self.get_token("verify")
        with self.db() as c:
            digest = c.execute("SELECT digest FROM account_tokens").fetchone()[0]
            payload = c.execute("SELECT payload FROM mail_outbox").fetchone()[0]
        self.assertEqual(digest, hashlib.sha256(token.encode()).hexdigest())
        self.assertNotIn(token, payload)
        self.assertNotIn("alice@example.test", payload)
        self.assertEqual(security.verify(self.db, token), "alice")
        self.assertTrue(security.status(self.db, "alice")["email_verified"])
        with self.assertRaisesRegex(ValueError, "invalid or expired"):
            security.verify(self.db, token)

    def test_newest_verification_invalidates_previous_link(self):
        first = self.get_token("verify")
        second = self.get_token("verify")
        with self.assertRaises(ValueError):
            security.verify(self.db, first)
        self.assertEqual(security.verify(self.db, second), "alice")

    def test_reset_is_uniform_and_does_not_enumerate_accounts(self):
        known = security.request_reset(self.db, "alice@example.test", self.root)
        unknown = security.request_reset(self.db, "unknown@example.test", self.root)
        invalid = security.request_reset(self.db, "a@example.test\r\nBcc:victim@example.test", self.root)
        self.assertEqual(known, unknown)
        self.assertEqual(known, invalid)
        self.assertEqual(known, security.request_reset(self.db, None, self.root))
        self.assertEqual(known, security.request_reset(self.db, "alice@example.test\n", self.root))
        with self.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM mail_outbox").fetchone()[0], 1)
        with patch.dict(os.environ, {"STUDIO_SECRET_KEY": "invalid"}):
            failed = security.request_reset(self.db, "alice@example.test", self.root)
            missing = security.request_reset(self.db, "other@example.test", self.root)
        self.assertEqual(failed, missing)
        self.assertEqual(failed, known)

    def test_reset_rotates_salt_revokes_all_sessions_and_tokens(self):
        self.sessions()
        verify_token = self.get_token("verify")
        token = self.get_token("reset")
        with self.db() as c:
            before = c.execute("SELECT salt,password FROM users WHERE id='alice'").fetchone()
        self.assertEqual(security.reset_password(self.db, token, "new-password-456"), "alice")
        with self.db() as c:
            after = c.execute("SELECT salt,password FROM users WHERE id='alice'").fetchone()
            self.assertEqual(c.execute("SELECT COUNT(*) FROM sessions WHERE uid='alice'").fetchone()[0], 0)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM account_tokens WHERE consumed=0").fetchone()[0], 0)
        self.assertNotEqual(before[0], after[0])
        self.assertNotEqual(before[1], after[1])
        self.assertEqual(after[1], security.password_digest("new-password-456", after[0]))
        self.assertTrue(security.is_verified(self.db, "alice"))
        self.assertIsNotNone(security.status(self.db, "alice")["password_changed_at"])
        with self.assertRaises(ValueError):
            security.reset_password(self.db, token, "another-password-789")
        with self.assertRaises(ValueError):
            security.verify(self.db, verify_token)

    def test_expiration_purpose_and_current_address_are_enforced(self):
        token = self.get_token("reset")
        with self.assertRaises(ValueError):
            security.verify(self.db, token)
        with self.db() as c:
            c.execute("UPDATE account_tokens SET expires=?", (int(time.time()) - 1,))
        with self.assertRaises(ValueError):
            security.reset_password(self.db, token, "new-password-456")
        token = self.get_token("verify")
        with self.db() as c:
            c.execute("UPDATE users SET email='new@example.test' WHERE id='alice'")
        with self.assertRaises(ValueError):
            security.verify(self.db, token)

    def test_password_change_checks_current_and_revokes_sessions(self):
        self.sessions()
        token = self.get_token("reset")
        with self.assertRaisesRegex(ValueError, "incorrect"):
            security.change_password(self.db, "alice", "wrong-password-123", "new-password-456")
        with self.assertRaisesRegex(ValueError, "between 12"):
            security.change_password(self.db, "alice", "old-password-123", "short")
        self.assertEqual(security.change_password(self.db, "alice", "old-password-123", "new-password-456"), "alice")
        self.assertFalse(security.is_verified(self.db, "alice"))
        with self.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)
        with self.assertRaises(ValueError):
            security.reset_password(self.db, token, "another-password-789")

    def test_unicode_passwords_can_be_changed_and_verified(self):
        new = "আমার-নতুন-পাসওয়ার্ড-১২৩"
        security.change_password(self.db, "alice", "old-password-123", new)
        security.change_password(self.db, "alice", new, "another-password-789")
        with self.db() as c:
            salt, hashed = c.execute("SELECT salt,password FROM users WHERE id='alice'").fetchone()
        self.assertEqual(hashed, security.password_digest("another-password-789", salt))

    def test_parallel_verify_consumes_exactly_once(self):
        token = self.get_token("verify")
        def consume(_):
            try:
                return security.verify(self.db, token)
            except ValueError:
                return None
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            outcomes = list(pool.map(consume, range(6)))
        self.assertEqual(outcomes.count("alice"), 1)

    def test_parallel_password_reset_consumes_exactly_once(self):
        token = self.get_token("reset")
        def consume(_):
            try:
                return security.reset_password(self.db, token, "new-password-456")
            except ValueError:
                return None
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(consume, range(2)))
        self.assertEqual(outcomes.count("alice"), 1)

    def test_rate_limit_is_persistent_atomic_expires_and_bounded(self):
        def hit(_):
            return security.rate_limit(self.db, "login:192.0.2.1", 4, 60)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(hit, range(16)))
        self.assertEqual(outcomes.count(True), 4)
        security.init(self.db)  # A restart/reinitialization must not reset it.
        self.assertFalse(security.rate_limit(self.db, "login:192.0.2.1", 4, 60))
        with self.db() as c:
            c.execute("UPDATE auth_rate_limits SET expires=?", (int(time.time()) - 1,))
        self.assertTrue(security.rate_limit(self.db, "login:192.0.2.1", 4, 60))
        with patch.object(security, "MAX_RATE_BUCKETS", 2):
            self.assertTrue(security.rate_limit(self.db, "second", 4, 60))
            self.assertFalse(security.rate_limit(self.db, "third", 4, 60))
        with self.db() as c:
            keys = c.execute("SELECT bucket FROM auth_rate_limits").fetchall()
        self.assertTrue(all(len(row[0]) == 64 for row in keys))
        self.assertFalse(any("192.0.2.1" in row[0] for row in keys))

    def test_reset_requests_are_limited_without_locking_account(self):
        responses = [security.request_reset(self.db, "alice@example.test", self.root) for _ in range(6)]
        self.assertTrue(all(response == responses[0] for response in responses))
        with self.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM account_tokens").fetchone()[0], security.REQUEST_LIMIT)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM account_tokens WHERE consumed=0").fetchone()[0], 1)
            salt, hashed = c.execute("SELECT salt,password FROM users WHERE id='alice'").fetchone()
        self.assertEqual(hashed, security.password_digest("old-password-123", salt))

    def test_links_use_configured_origin_and_bad_origins_rollback(self):
        with patch.dict(os.environ, {"PUBLIC_ORIGIN": "https://studio.example.test"}):
            self.get_token("verify")
        message = json.loads(next((self.root / "mail-outbox").glob("*.json")).read_text())
        self.assertIn("https://studio.example.test/account/verify?token=", message["text"])
        with patch.dict(os.environ, {"PUBLIC_ORIGIN": "https://attacker.test@studio.example.test"}):
            with self.assertRaisesRegex(ValueError, "PUBLIC_ORIGIN"):
                security.request_verification(self.db, "alice", self.root)
        with self.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM account_tokens WHERE consumed=0").fetchone()[0], 1)

    def test_session_guard_rechecks_revocation_after_lookup_and_commit(self):
        self.sessions()
        token_hash = hashlib.sha256(b"0").hexdigest()
        protected = security.session_db(self.db, "alice", token_hash)
        with protected() as c:
            c.execute("BEGIN IMMEDIATE")  # Already held by the wrapper.
            self.assertEqual(c.execute("SELECT email FROM users WHERE id='alice'").fetchone()[0], "alice@example.test")
            c.commit()
            with self.db() as raw:
                raw.execute("BEGIN IMMEDIATE")
                raw.execute("DELETE FROM sessions WHERE token=?", (token_hash,))
            with self.assertRaisesRegex(PermissionError, "expired or revoked"):
                c.execute("UPDATE users SET email='wrong@example.test' WHERE id='alice'")
        with self.db() as c:
            self.assertEqual(c.execute("SELECT email FROM users WHERE id='alice'").fetchone()[0], "alice@example.test")

    def test_session_guard_rejects_expired_and_wrong_account_tokens(self):
        self.sessions()
        token_hash = hashlib.sha256(b"0").hexdigest()
        with self.assertRaises(PermissionError):
            with security.session_db(self.db, "someone-else", token_hash)():
                pass
        with self.db() as c:
            c.execute("UPDATE sessions SET expires=? WHERE token=?", (int(time.time()) - 1, token_hash))
        connection = security.session_db(self.db, "alice", token_hash)()
        with self.assertRaises(PermissionError):
            connection.execute("SELECT 1")
        self.assertTrue(connection.closed)

    def test_session_guard_allows_password_rotation_then_rejects_old_session(self):
        self.sessions()
        token_hash = hashlib.sha256(b"0").hexdigest()
        protected = security.session_db(self.db, "alice", token_hash)
        security.change_password(protected, "alice", "old-password-123", "new-password-456")
        with self.assertRaises(PermissionError):
            security.request_verification(protected, "alice", self.root)


if __name__ == "__main__":
    unittest.main()
