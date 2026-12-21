"""Real HTTP account/team regressions; all provider networking is forbidden.

The tests start the real gateway and HTTP clients in one test process tree.
Queued account messages are delivered only to the private local file sink.
The small video fixture tests authorization, not rendering or video playback.
Static JavaScript parsing is not a rendered-browser test.
"""
import hashlib
from html.parser import HTMLParser
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
import uuid

import database
import mailer

ROOT = Path(__file__).resolve().parent
PASSWORD = "a-long-local-test-password"
SERVER_BOOT = r"""
import os
from pathlib import Path
import smtplib
import urllib.request

def forbidden(*args, **kwargs):
    # No address, request body, token or credential is logged.
    Path(os.environ['STUDIO_TEST_OUTBOUND_MARKER']).write_text('A provider call was blocked.')
    raise RuntimeError('Provider networking is forbidden in this HTTP regression.')

smtplib.SMTP = forbidden
smtplib.SMTP_SSL = forbidden
urllib.request.urlopen = forbidden
import gateway
gateway.asset_store.client = forbidden
gateway.billing._stripe_request = forbidden
gateway.publishing.request = forbidden
gateway.main()
"""


class V20HTTP(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.state = Path(self.directory.name)
        self.db_path = self.state / "accounts.sqlite"
        self.outbound_marker = self.state / "blocked-provider-call"
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            self.port = listener.getsockname()[1]
        self.origin = "http://127.0.0.1:" + str(self.port)
        # Intentionally do not inherit provider credentials or proxy settings.
        self.environment = {
            "PATH": os.getenv("PATH", "/usr/bin:/bin"), "PYTHONUNBUFFERED": "1",
            "STUDIO_STATE": str(self.state), "STUDIO_ENV": "development",
            "PUBLIC_ORIGIN": self.origin, "BIND": "127.0.0.1", "PORT": str(self.port),
            "DATABASE_URL": "", "MAIL_MODE": "file", "MAIL_WORKER": "0",
            "LOCAL_RENDER_WORKERS": "0", "PUBLISH_WORKER": "0", "ENABLE_LIVE_PUBLISH": "0",
            "BILLING_MODE": "sandbox", "STORAGE_DRIVER": "local", "SECURE_COOKIE": "0",
            "REQUIRE_EMAIL_VERIFICATION": "0", "ADMIN_USER_IDS": "",
            "STUDIO_TEST_OUTBOUND_MARKER": str(self.outbound_marker),
        }
        self.process = None
        self.log = (self.state / "gateway.log").open("ab")
        self.addCleanup(self.directory.cleanup)
        self.addCleanup(self.log.close)
        self.addCleanup(self.stop)
        self.start()

    def tearDown(self):
        self.stop()
        self.assertFalse(self.outbound_marker.exists(), "A real gateway path attempted an external provider call.")

    def db(self):
        raw = sqlite3.connect(self.db_path, timeout=15)
        raw.execute("PRAGMA foreign_keys=ON")
        return database.Connection(raw, "sqlite")

    def start(self):
        self.process = subprocess.Popen([sys.executable, "-c", SERVER_BOOT], cwd=ROOT,
                                        env=self.environment, stdin=subprocess.DEVNULL,
                                        stdout=self.log, stderr=self.log)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                self.log.flush()
                self.fail("Gateway exited during startup: " + (self.state / "gateway.log").read_text()[-2000:])
            try:
                if self.call("/readyz")[0] == 200:
                    return
            except (OSError, http.client.HTTPException):
                pass
            time.sleep(0.04)
        self.fail("Gateway did not become ready within 15 seconds")

    def stop(self):
        if self.process is not None:
            if self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=5)
            self.process = None

    def restart(self, **changes):
        self.stop()
        self.environment.update(changes)
        self.start()

    def clear_auth_limits(self):
        # This suite exercises behavior after authorization, not throttling.
        # Clear the persistent IP bucket so 8/min does not hide later assertions.
        with self.db() as connection:
            connection.execute("DELETE FROM auth_rate_limits")

    def call(self, path, body=None, user=None, workspace=None, headers=None, method=None):
        request_headers = {"Origin": self.origin, "Content-Type": "application/json"}
        if user:
            request_headers["Cookie"] = user["cookie"] if isinstance(user, dict) else user
        if workspace:
            request_headers["X-Workspace-ID"] = workspace
        request_headers.update(headers or {})
        if body is not None and path.startswith("/auth/"):
            self.clear_auth_limits()
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            connection.request(method or ("GET" if body is None else "POST"), path,
                               body=None if body is None else json.dumps(body).encode(), headers=request_headers)
            response = connection.getresponse()
            raw = response.read()
            value = json.loads(raw) if raw and "application/json" in response.getheader("Content-Type", "") else raw
            return response.status, value, response.headers
        finally:
            connection.close()

    def expect(self, status, path, body=None, **options):
        actual, value, _ = self.call(path, body, **options)
        self.assertEqual(actual, status, f"{path.split('?')[0]} returned {actual}: {value!r}")
        return value

    def register(self, name, verified=False):
        email = name + "@example.test"
        status, result, headers = self.call("/auth/register", {"email": email, "password": PASSWORD})
        self.assertEqual(status, 200, result)
        self.assertTrue(result["verification_queued"])
        self.assertFalse(result["email_verified"])
        cookie_header = headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie_header)
        self.assertIn("SameSite=Lax", cookie_header)
        user = {"email": email, "cookie": cookie_header.split(";", 1)[0]}
        user["id"] = self.expect(200, "/auth/me", user=user)["id"]
        if verified:
            self.verify(user)
        return user

    def mail_token(self, user, purpose):
        with self.db() as connection:
            row = connection.execute("""SELECT digest,mail_id FROM account_tokens
                WHERE uid=? AND purpose=? AND consumed=0 ORDER BY created DESC LIMIT 1""",
                                     (user["id"], purpose)).fetchone()
        self.assertIsNotNone(row, "Expected a queued account link")
        digest, mail_id = row
        with patch.dict(os.environ, self.environment, clear=True):
            for _ in range(50):
                if not mailer.run_one(self.db, self.state):
                    break
        file = self.state / "mail-outbox" / (mail_id + ".json")
        self.assertTrue(file.is_file(), "Queued account mail was not delivered to the private file sink")
        self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(file.parent.stat().st_mode), 0o700)
        message = json.loads(file.read_text())
        self.assertEqual(message["to"], user["email"])
        link = next(line for line in message["text"].splitlines() if line.startswith(self.origin + "/account/"))
        parts = urlsplit(link)
        self.assertEqual(parts.path, "/account/" + purpose)
        token = parse_qs(parts.query)["token"][0]
        self.assertEqual(hashlib.sha256(token.encode()).hexdigest(), digest)
        with self.db() as connection:
            encrypted, status = connection.execute("SELECT payload,status FROM mail_outbox WHERE id=?", (mail_id,)).fetchone()
        self.assertEqual(status, "sent")
        self.assertNotIn(token, encrypted)
        return token

    def verify(self, user):
        token = self.mail_token(user, "verify")
        self.expect(200, "/auth/verify", {"token": token})
        self.assertTrue(self.expect(200, "/auth/me", user=user)["email_verified"])
        return token

    def consumed(self, token):
        with self.db() as connection:
            row = connection.execute("SELECT consumed FROM account_tokens WHERE digest=?",
                                     (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
        return row[0] if row else None

    def expire(self, token):
        with self.db() as connection:
            connection.execute("UPDATE account_tokens SET expires=0 WHERE digest=?",
                               (hashlib.sha256(token.encode()).hexdigest(),))

    def team(self, owner, name="HTTP team"):
        team = self.expect(201, "/api/workspaces/create", {"name": name}, user=owner)
        self.expect(200, "/api/workspaces/switch", {"workspace": team["id"]}, user=owner)
        return team["id"]

    def invite(self, owner, workspace, user, role):
        return self.expect(201, "/api/workspaces/invite", {"email": user["email"], "role": role},
                           user=owner, workspace=workspace)

    def join(self, owner, workspace, user, role):
        invitation = self.invite(owner, workspace, user, role)
        result = self.expect(200, "/api/workspaces/accept", {"token": invitation["token"]}, user=user)
        self.assertEqual((result["id"], result["role"]), (workspace, role))
        self.expect(200, "/api/workspaces/switch", {"workspace": workspace}, user=user)
        return invitation

    def video_fixture(self, workspace):
        project = uuid.uuid4().hex
        folder = self.state / workspace / "projects" / project
        folder.mkdir(parents=True)
        (folder / "project.json").write_text(json.dumps({"id": project, "title": "Access test fixture",
                                                       "status": "ready", "scenes": ["Fixture"]}))
        payload = b"private authorization fixture, not an encoded video"
        (folder / "video.mp4").write_bytes(payload)
        return project, payload

    def test_verification_file_delivery_get_is_inert_and_post_is_expiring_single_use(self):
        user = self.register("verify")
        token = self.mail_token(user, "verify")
        path = "/account/verify?token=" + token
        self.expect(200, path)
        self.expect(200, path, method="HEAD")
        self.assertEqual(self.consumed(token), 0)
        self.assertFalse(self.expect(200, "/auth/me", user=user)["email_verified"])
        self.expect(400, "/auth/verify", {"token": "invalid-token"})
        self.expire(token)
        self.expect(400, "/auth/verify", {"token": token})
        self.assertFalse(self.expect(200, "/auth/me", user=user)["email_verified"])
        self.expect(200, "/auth/resend-verification", {}, user=user)
        replacement = self.mail_token(user, "verify")
        self.assertNotEqual(token, replacement)
        self.expect(200, "/auth/verify", {"token": replacement})
        self.assertEqual(self.consumed(replacement), 1)
        self.expect(400, "/auth/verify", {"token": replacement})
        self.assertTrue(self.expect(200, "/auth/me", user=user)["email_verified"])
        self.expect(403, "/auth/resend-verification", {}, user=user, headers={"Origin": "https://foreign.invalid"})

    def test_password_reset_rejects_expired_links_and_revokes_every_session(self):
        user = self.register("reset")
        status, _, headers = self.call("/auth/login", {"email": user["email"], "password": PASSWORD})
        self.assertEqual(status, 200)
        other_session = {**user, "cookie": headers["Set-Cookie"].split(";", 1)[0]}
        self.team(user, "Session selection before reset")
        self.assertEqual(self.expect(200, "/api/account", user=user)["active_sessions"], 2)
        known = self.expect(200, "/auth/forgot", {"email": user["email"]})
        unknown = self.expect(200, "/auth/forgot", {"email": "nobody@example.test"})
        self.assertEqual(known, unknown)
        token = self.mail_token(user, "reset")
        self.expect(200, "/account/reset?token=" + token)
        self.assertEqual(self.consumed(token), 0)
        self.expect(400, "/auth/reset", {"token": token, "password": "too-short"})
        self.assertEqual(self.consumed(token), 0)
        self.expire(token)
        new_password = "a-replacement-local-password"
        self.expect(400, "/auth/reset", {"token": token, "password": new_password})
        self.assertEqual(self.expect(200, "/api/account", user=user)["active_sessions"], 2)
        self.expect(200, "/auth/forgot", {"email": user["email"]})
        replacement = self.mail_token(user, "reset")
        self.expect(200, "/auth/reset", {"token": replacement, "password": new_password})
        self.assertEqual(self.consumed(replacement), 1)
        self.expect(400, "/auth/reset", {"token": replacement, "password": new_password})
        self.expect(401, "/auth/me", user=user)
        self.expect(401, "/auth/me", user=other_session)
        self.expect(401, "/api/workspaces/create", {"name": "Revoked session write"}, user=user)
        self.expect(400, "/auth/login", {"email": user["email"], "password": PASSWORD})
        with self.db() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM sessions WHERE uid=?", (user["id"],)).fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_sessions").fetchone()[0], 0)
        status, _, headers = self.call("/auth/login", {"email": user["email"], "password": new_password})
        self.assertEqual(status, 200)
        new_session = {**user, "cookie": headers["Set-Cookie"].split(";", 1)[0]}
        self.assertTrue(self.expect(200, "/auth/me", user=new_session)["email_verified"])

    def test_strict_verification_restart_and_admin_diagnostics_do_not_send(self):
        admin = self.register("operator")
        regular = self.register("regular")
        self.restart(REQUIRE_EMAIL_VERIFICATION="1", ADMIN_USER_IDS=admin["id"])
        self.expect(200, "/account.html", user=admin)
        self.expect(200, "/api/account", user=admin)
        for path in ("/api/overview", "/api/workspaces", "/api/projects", "/api/admin/readiness"):
            value = self.expect(403, path, user=admin)
            self.assertEqual(value["code"], "verification_required")
        self.expect(403, "/api/projects", {"script": "A blocked scene."}, user=admin)
        self.verify(admin)
        self.verify(regular)
        self.expect(200, "/api/overview", user=admin)
        self.expect(403, "/api/admin/readiness", user=regular)
        self.expect(403, "/api/admin/readiness/run", {"probe": "all"}, user=regular)
        self.expect(403, "/api/admin/audit", user=regular)
        with self.db() as connection:
            mail_count = connection.execute("SELECT count(*) FROM mail_outbox").fetchone()[0]
        report = self.expect(200, "/api/admin/readiness", user=admin)
        self.assertFalse(report["network_requested"])
        self.assertFalse(report["production_release_verified"])
        self.assertEqual(report["last_runs"], [])
        result = self.expect(200, "/api/admin/readiness/run", {"probe": "all"}, user=admin)
        observed = {check["id"]: check for check in result["checks"]}
        for probe in ("mail", "stripe", "storage"):
            self.assertEqual(observed[probe]["status"], "not_tested")
        self.assertEqual(observed["database"]["status"], "passed")
        self.assertEqual(observed["state"]["status"], "passed")
        report = self.expect(200, "/api/admin/readiness", user=admin)
        self.assertEqual(len(report["last_runs"]), 1)
        self.expect(400, "/api/admin/readiness/run", {"probe": "https://foreign.invalid"}, user=admin)
        with self.db() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM mail_outbox").fetchone()[0], mail_count)
            self.assertEqual(connection.execute("SELECT count(*) FROM verification_runs").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM publish_jobs").fetchone()[0], 0)
        self.assertFalse(self.outbound_marker.exists())

    def test_team_roles_invite_identity_stale_scope_drafts_and_revocation(self):
        owner = self.register("owner", verified=True)
        editor = self.register("editor")
        viewer = self.register("viewer", verified=True)
        outsider = self.register("outsider", verified=True)
        workspace = self.team(owner)
        invitation = self.invite(owner, workspace, editor, "editor")
        self.expect(403, "/api/workspaces/accept", {"token": invitation["token"]}, user=editor)
        self.expect(403, "/api/workspaces/accept", {"token": invitation["token"]}, user=outsider)
        with self.db() as connection:
            self.assertEqual(connection.execute("SELECT status FROM workspace_invites WHERE id=?", (invitation["id"],)).fetchone()[0], "pending")
        self.verify(editor)
        self.expect(200, "/api/workspaces/accept", {"token": invitation["token"]}, user=editor)
        self.expect(400, "/api/workspaces/accept", {"token": invitation["token"]}, user=editor)
        self.expect(200, "/api/workspaces/switch", {"workspace": workspace}, user=editor)
        self.join(owner, workspace, viewer, "viewer")
        self.assertEqual(self.expect(200, "/api/workspaces/current", user=viewer)["permissions"], ["read"])
        self.expect(403, "/api/workspaces/switch", {"workspace": workspace}, user=outsider)

        brand = {"name": "Shared brand", "color": "#3366ff"}
        missing = self.expect(409, "/api/brands", brand, user=owner)
        self.assertEqual(missing["code"], "workspace_header_required")
        stale = self.expect(409, "/api/brands", brand, user=owner, workspace=owner["id"])
        self.assertEqual(stale["code"], "workspace_changed")
        self.expect(409, "/api/projects", user=editor, workspace=editor["id"])
        self.expect(201, "/api/brands", brand, user=editor, workspace=workspace)
        self.expect(403, "/api/brands", brand, user=viewer, workspace=workspace)
        self.expect(403, "/api/projects", {"title": "Viewer cannot render", "script": "One scene."}, user=viewer, workspace=workspace)
        self.expect(403, "/api/workspaces/members", user=editor, workspace=workspace)
        members = self.expect(200, "/api/workspaces/members", user=owner, workspace=workspace)
        self.assertEqual(len(members["members"]), 3)
        self.expect(403, "/api/workspaces/member", {"member": owner["id"], "role": "remove"}, user=owner, workspace=workspace)
        self.expect(403, "/api/workspaces/invite", {"email": outsider["email"], "role": "viewer"}, user=editor, workspace=workspace)

        project, payload = self.video_fixture(workspace)
        asset = "/projects/" + project + "/video.mp4"
        self.assertEqual(self.expect(200, asset, user=editor, workspace=workspace), payload)
        self.assertEqual(self.expect(200, asset, user=viewer, workspace=workspace), payload)
        self.expect(404, asset, user=outsider)
        draft = {"project": project, "mode": "draft", "providers": ["youtube"],
                 "metadata": {"youtube": {"title": "Team draft", "description": "Local fixture", "hashtags": "#test"}}}
        job = self.expect(201, "/api/publish", draft, user=editor, workspace=workspace)["ids"][0]
        self.expect(403, "/api/publish", draft, user=viewer, workspace=workspace)
        self.expect(403, "/api/publish", dict(draft, mode="now"), user=editor, workspace=workspace)
        self.expect(403, "/api/publish", dict(draft, mode="schedule", due=int(time.time()) + 3600), user=editor, workspace=workspace)
        self.expect(403, "/api/publish/action", {"id": job, "action": "submit"}, user=editor, workspace=workspace)
        self.expect(403, "/api/calendar/reschedule", {"ids": [job], "due": int(time.time()) + 3600}, user=editor, workspace=workspace)
        for path in ("/api/social/connect", "/api/social/disconnect"):
            self.expect(403, path, {"provider": "youtube"}, user=editor, workspace=workspace)
        for path in ("/api/billing/sandbox", "/api/billing/checkout", "/api/billing/portal"):
            self.expect(403, path, {"plan": "creator"}, user=editor, workspace=workspace)
        self.expect(403, "/api/admin", user=editor, workspace=workspace)
        # v2.1: an owner must review a current destination/audience and explicitly
        # approve. A legacy bare submit must not bypass those requirements.
        self.expect(400, "/api/publish/action", {"id": job, "action": "submit"}, user=owner, workspace=workspace)
        self.expect(400, "/api/calendar/reschedule", {"ids": [job], "due": int(time.time()) + 3600}, user=owner, workspace=workspace)
        self.assertEqual(self.expect(200, "/api/publish", user=viewer, workspace=workspace)[0]["status"], "draft")
        self.expect(200, "/api/publish/action", {"id": job, "action": "cancel"}, user=owner, workspace=workspace)

        # Role updates and membership removal affect the next request, even when
        # the browser still has a selected workspace and an old page open.
        self.expect(200, "/api/workspaces/member", {"member": editor["id"], "role": "viewer"}, user=owner, workspace=workspace)
        self.expect(403, "/api/brands", brand, user=editor, workspace=workspace)
        self.expect(200, "/api/workspaces/member", {"member": viewer["id"], "role": "remove"}, user=owner, workspace=workspace)
        for path in ("/api/workspaces/current", "/api/projects", "/api/publish", asset):
            self.expect(403, path, user=viewer, workspace=workspace)
        choices = self.expect(200, "/api/workspaces", user=viewer)
        self.assertIsNone(choices["current"])
        self.assertEqual({item["id"] for item in choices["items"]}, {viewer["id"]})
        self.expect(200, "/api/account", user=viewer)
        self.expect(200, "/api/workspaces/switch", {"workspace": viewer["id"]}, user=viewer)
        self.expect(404, asset, user=viewer)
        self.expect(409, asset, user=viewer, workspace=workspace)

    def test_owner_credit_pool_is_shared_and_nonowners_cannot_read_private_ledger(self):
        owner = self.register("billing-owner", verified=True)
        editor = self.register("billing-editor", verified=True)
        viewer = self.register("billing-viewer", verified=True)
        workspace = self.team(owner, "First shared pool")
        self.join(owner, workspace, editor, "editor")
        self.join(owner, workspace, viewer, "viewer")
        base = self.expect(200, "/api/billing", user=owner, workspace=workspace)
        self.assertEqual((base["balance"], base["reserved"], base["available"]), (30, 0, 30))
        self.assertTrue(base["can_manage"])
        self.assertTrue(base["shared_pool"])
        self.assertIn("ledger", base)
        body = {"title": "Shared owner credits", "script": "One scene.", "style": "minimal"}
        self.expect(200, "/api/workspaces/switch", {"workspace": owner["id"]}, user=owner)
        personal_job = self.expect(201, "/api/projects", body, user=owner, workspace=owner["id"])
        shared_job = self.expect(201, "/api/projects", body, user=editor, workspace=workspace)
        self.expect(200, "/api/workspaces/switch", {"workspace": workspace}, user=owner)
        bill = self.expect(200, "/api/billing", user=owner, workspace=workspace)
        self.assertEqual((bill["balance"], bill["reserved"], bill["available"]), (30, 2, 28))
        for user in (editor, viewer):
            limited = self.expect(200, "/api/billing", user=user, workspace=workspace)
            self.assertEqual(set(limited), {"plan", "balance", "available", "reserved", "used", "mode", "can_manage", "shared_pool"})
            self.assertFalse(limited["can_manage"])
            self.assertEqual(limited["reserved"], 2)
            overview = self.expect(200, "/api/overview", user=user, workspace=workspace)
            self.assertNotIn("ledger", overview["billing"])
            self.assertNotIn("invoices", overview["billing"])
        listing = self.expect(200, "/api/projects", user=editor, workspace=workspace)
        self.assertEqual({job["id"] for job in listing}, {shared_job["id"]})
        self.expect(400, "/api/jobs/action", {"id": personal_job["id"], "action": "cancel"}, user=editor, workspace=workspace)
        second_workspace = self.team(owner, "Second shared pool")
        self.expect(400, "/api/projects", body, user=owner, workspace=second_workspace)
        self.assertEqual(self.expect(200, "/api/billing", user=owner, workspace=second_workspace)["reserved"], 2)
        with self.db() as connection:
            self.assertEqual(connection.execute("SELECT DISTINCT uid FROM credit_reservations").fetchall(), [(owner["id"],)])
            self.assertEqual(connection.execute("SELECT count(*) FROM billing_accounts WHERE uid IN (?,?)", (workspace, second_workspace)).fetchone()[0], 0)
        self.expect(403, "/api/jobs/action", {"id": shared_job["id"], "action": "cancel"}, user=viewer, workspace=workspace)
        self.expect(200, "/api/jobs/action", {"id": shared_job["id"], "action": "cancel"}, user=editor, workspace=workspace)
        self.expect(200, "/api/workspaces/switch", {"workspace": owner["id"]}, user=owner)
        self.expect(200, "/api/jobs/action", {"id": personal_job["id"], "action": "cancel"}, user=owner, workspace=owner["id"])
        owner_bill = self.expect(200, "/api/billing", user=owner, workspace=owner["id"])
        self.assertEqual((owner_bill["reserved"], owner_bill["available"]), (0, 30))
        self.expect(200, "/api/workspaces/switch", {"workspace": editor["id"]}, user=editor)
        editor_bill = self.expect(200, "/api/billing", user=editor, workspace=editor["id"])
        self.assertEqual((editor_bill["reserved"], editor_bill["available"]), (0, 30))
        self.assertFalse(editor_bill["shared_pool"])


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ids, self.scripts, self.labels = [], [], []

    def handle_starttag(self, tag, attributes):
        values = dict(attributes)
        if values.get("id"):
            self.ids.append(values["id"])
        if tag == "script" and values.get("src"):
            self.scripts.append(values["src"])
        if tag == "label" and values.get("for"):
            self.labels.append(values["for"])


class V20StaticContract(unittest.TestCase):
    def test_account_team_and_diagnostic_controls_and_javascript_parse(self):
        controls = {
            "login.html": {"login-form", "email", "password", "login-submit", "toggle-register", "toggle-forgot"},
            "account.html": {"resend", "change-password", "account-email", "session-count", "current-password", "new-password"},
            "account-link.html": {"link-form", "link-submit", "new-password", "status"},
            "invite.html": {"invite-form", "invite-token", "invite-submit", "invite-account"},
            "team.html": {"workspace-select", "create-workspace", "invite-member", "members", "invitations"},
            "diagnostics.html": {"run-all", "checks", "check-history", "local-ready", "production-ready"},
        }
        scripts = {"studio.js", "account.js", "manage.js", "workspace-context.js"}
        for name, required in controls.items():
            with self.subTest(page=name):
                parser = PageParser()
                parser.feed((ROOT / name).read_text())
                self.assertEqual(len(parser.ids), len(set(parser.ids)), "HTML contains duplicate IDs")
                self.assertTrue(required.issubset(parser.ids), "A required interactive control is missing")
                self.assertTrue(set(parser.labels).issubset(parser.ids), "A label points to a missing control")
                self.assertTrue(parser.scripts)
                for script in parser.scripts:
                    self.assertTrue(script.startswith("/") and "://" not in script)
                    self.assertTrue((ROOT / script.lstrip("/")).is_file())
                    scripts.add(script.lstrip("/"))
        node = shutil.which("node") or os.getenv("CODEX_PRIMARY_RUNTIME_NODE")
        if not node or not Path(node).is_file():
            self.skipTest("Node is unavailable for static JavaScript parsing; HTML contracts were checked")
        for script in sorted(scripts):
            with self.subTest(script=script):
                result = subprocess.run([node, "--check", str(ROOT / script)], capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
