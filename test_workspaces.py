"""Workspace, invitation and transactional authorization regression tests."""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
import uuid
from unittest.mock import patch

import billing
import database
import workspaces


class WorkspaceFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.environment = patch.dict(os.environ, {
            'DATABASE_URL': '', 'BILLING_MODE': 'sandbox',
            'PUBLIC_ORIGIN': 'http://127.0.0.1:8000',
            'MAX_OWNED_WORKSPACES': '10', 'MAX_WORKSPACE_MEMBERS': '50',
        })
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.db = lambda: database.connect(self.root / 'workspaces.sqlite')
        database.configure(self.db)
        self.users = {name: uuid.uuid4().hex for name in ('owner', 'admin', 'editor', 'viewer', 'other')}
        self.sessions = {name: hashlib.sha256((name + uuid.uuid4().hex).encode()).hexdigest()
                         for name in self.users}
        with self.db() as c:
            c.executescript('''
                CREATE TABLE users(id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL,
                    salt TEXT NOT NULL, password TEXT NOT NULL);
                CREATE TABLE sessions(token TEXT PRIMARY KEY, uid TEXT REFERENCES users(id), expires BIGINT);
                CREATE TABLE scoped_mutations(id TEXT PRIMARY KEY, workspace TEXT NOT NULL)
            ''')
            for name, uid in self.users.items():
                c.execute('INSERT INTO users VALUES(?,?,?,?)', (uid, name + '@example.test', '', ''))
                c.execute('INSERT INTO sessions VALUES(?,?,?)', (self.sessions[name], uid, int(time.time()) + 3600))
        workspaces.init(self.db)
        self.owner = self.users['owner']
        self.team = workspaces.create(self.db, self.owner, 'Studio team')
        self.wid = self.team['id']

    def join(self, name, role=None, inviter='owner'):
        invitation = workspaces.invite(self.db, self.users[inviter], self.wid,
                                      name + '@example.test', role or name)
        workspace = workspaces.accept(self.db, self.users[name], invitation['token'], True)
        return workspace

    def scoped_write(self, factory):
        with factory() as c:
            c.execute('BEGIN IMMEDIATE')
            c.execute('INSERT INTO scoped_mutations VALUES(?,?)', (uuid.uuid4().hex, self.wid))


class WorkspaceTests(WorkspaceFixture):
    def test_personal_uses_legacy_uid_and_creation_is_idempotent(self):
        first = workspaces.ensure_personal(self.db, self.owner)
        again = workspaces.ensure_personal(self.db, self.owner)
        self.assertEqual(first, again)
        self.assertEqual((first['id'], first['billing_uid'], first['role'], first['kind']),
                         (self.owner, self.owner, 'owner', 'personal'))
        self.assertNotEqual(self.wid, self.owner)
        self.assertEqual((self.team['billing_uid'], self.team['owner_uid']), (self.owner, self.owner))
        with self.db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM billing_accounts').fetchone()[0], 0)
            self.assertEqual(c.execute('SELECT count(*) FROM studio_workspaces').fetchone()[0], 2)
            self.assertEqual(c.execute('SELECT count(*) FROM billing_workspaces').fetchone()[0], 2)

    def test_listing_is_membership_scoped(self):
        outsider = self.users['other']
        foreign = workspaces.create(self.db, outsider, 'Other team')
        self.assertEqual({w['id'] for w in workspaces.listing(self.db, self.owner)}, {self.owner, self.wid})
        self.assertEqual({w['id'] for w in workspaces.listing(self.db, outsider)}, {outsider, foreign['id']})
        with self.assertRaises(PermissionError):
            workspaces.require(self.db, outsider, self.wid)
        with self.assertRaises(PermissionError):
            workspaces.switch(self.db, outsider, self.sessions['other'], self.wid)

    def test_roles_match_allowed_operations(self):
        expected = {
            'viewer': {'read'},
            'editor': {'read', 'content.write'},
            'admin': {'read', 'content.write', 'publish.write', 'connections.write', 'members.manage'},
            'owner': {'read', 'content.write', 'publish.write', 'connections.write', 'members.manage', 'billing.manage'},
        }
        for role in ('admin', 'editor', 'viewer'):
            self.join(role)
        for role, allowed in expected.items():
            for permission in expected['owner']:
                with self.subTest(role=role, permission=permission):
                    if permission in allowed:
                        result = workspaces.require(self.db, self.users[role], self.wid, permission)
                        self.assertEqual(set(result['permissions']), allowed)
                    else:
                        with self.assertRaises(PermissionError):
                            workspaces.require(self.db, self.users[role], self.wid, permission)
        self.assertEqual(len(workspaces.members(self.db, self.owner, self.wid)), 4)
        with self.assertRaises(PermissionError):
            workspaces.members(self.db, self.users['editor'], self.wid)

    def test_selection_is_per_session_and_requires_real_session_owner(self):
        session2 = hashlib.sha256(b'owner-session-2').hexdigest()
        with self.db() as c:
            c.execute('INSERT INTO sessions VALUES(?,?,?)', (session2, self.owner, int(time.time()) + 3600))
        self.assertEqual(workspaces.resolve(self.db, self.owner, self.sessions['owner'])['id'], self.owner)
        workspaces.switch(self.db, self.owner, self.sessions['owner'], self.wid)
        self.assertEqual(workspaces.resolve(self.db, self.owner, self.sessions['owner'])['id'], self.wid)
        self.assertEqual(workspaces.resolve(self.db, self.owner, session2)['id'], self.owner)
        with self.assertRaises(PermissionError):
            workspaces.switch(self.db, self.owner, self.sessions['other'], self.wid)
        with self.assertRaises(PermissionError):
            workspaces.resolve(self.db, self.owner, 'invalid')
        with self.db() as c:
            c.execute('UPDATE sessions SET expires=0 WHERE token=?', (session2,))
        with self.assertRaises(PermissionError):
            workspaces.resolve(self.db, self.owner, session2)

    def test_membership_removal_denies_selected_scope_until_explicit_switch(self):
        self.join('editor')
        uid = self.users['editor']; session = self.sessions['editor']
        workspaces.switch(self.db, uid, session, self.wid)
        workspaces.update_member(self.db, self.owner, self.wid, uid)
        with self.assertRaises(PermissionError):
            workspaces.resolve(self.db, uid, session)
        with self.db() as c:
            self.assertEqual(c.execute('SELECT workspace FROM workspace_sessions WHERE token=?', (session,)).fetchone()[0], self.wid)
        workspaces.switch(self.db, uid, session, uid)
        self.assertEqual(workspaces.resolve(self.db, uid, session)['id'], uid)

    def test_session_deletion_cascades_selection(self):
        workspaces.switch(self.db, self.owner, self.sessions['owner'], self.wid)
        with self.db() as c:
            c.execute('DELETE FROM sessions WHERE token=?', (self.sessions['owner'],))
        with self.db() as c:
            self.assertIsNone(c.execute('SELECT 1 FROM workspace_sessions WHERE token=?', (self.sessions['owner'],)).fetchone())

    def test_invitation_hash_storage_verified_identity_and_single_use(self):
        invite = workspaces.invite(self.db, self.owner, self.wid, ' EDITOR@EXAMPLE.TEST ', 'editor')
        self.assertEqual(invite['delivery'], 'manual')
        self.assertTrue(invite['url'].endswith('/invite.html?token=' + invite['token']))
        self.assertEqual(invite['expires'] - int(time.time()), 7 * 86400)
        with self.db() as c:
            row = c.execute('SELECT * FROM workspace_invites WHERE id=?', (invite['id'],)).fetchone()
        self.assertNotIn(invite['token'], row)
        self.assertIn(hashlib.sha256(invite['token'].encode()).hexdigest(), row)
        self.assertNotIn(invite['token'], json.dumps(workspaces.invites(self.db, self.owner, self.wid)))
        self.assertNotIn('token_hash', json.dumps(workspaces.invites(self.db, self.owner, self.wid)))
        for unverified in (False, 1, 'true', None):
            with self.assertRaises(PermissionError):
                workspaces.accept(self.db, self.users['editor'], invite['token'], unverified)
        with self.assertRaises(PermissionError):
            workspaces.accept(self.db, self.users['other'], invite['token'], True)
        result = workspaces.accept(self.db, self.users['editor'], invite['token'], True)
        self.assertEqual((result['id'], result['role']), (self.wid, 'editor'))
        with self.assertRaises(ValueError):
            workspaces.accept(self.db, self.users['editor'], invite['token'], True)
        self.assertEqual(workspaces.invites(self.db, self.owner, self.wid)[0]['status'], 'accepted')

    def test_replacement_revocation_expiry_and_wrong_workspace_are_safe(self):
        first = workspaces.invite(self.db, self.owner, self.wid, 'editor@example.test', 'editor')
        second = workspaces.invite(self.db, self.owner, self.wid, 'editor@example.test', 'viewer')
        with self.assertRaises(ValueError):
            workspaces.accept(self.db, self.users['editor'], first['token'], True)
        another = workspaces.create(self.db, self.owner, 'Another')
        with self.assertRaises(ValueError):
            workspaces.revoke_invite(self.db, self.owner, another['id'], second['id'])
        workspaces.revoke_invite(self.db, self.owner, self.wid, second['id'])
        with self.assertRaises(ValueError):
            workspaces.accept(self.db, self.users['editor'], second['token'], True)
        third = workspaces.invite(self.db, self.owner, self.wid, 'editor@example.test', 'editor')
        with self.db() as c:
            c.execute('UPDATE workspace_invites SET expires=0 WHERE id=?', (third['id'],))
        with self.assertRaises(ValueError):
            workspaces.accept(self.db, self.users['editor'], third['token'], True)
        self.assertEqual(next(i for i in workspaces.invites(self.db, self.owner, self.wid) if i['id'] == third['id'])['status'], 'expired')

    def test_personal_cannot_be_shared_and_invalid_inputs_do_not_mutate(self):
        with self.assertRaises(PermissionError):
            workspaces.invite(self.db, self.owner, self.owner, 'editor@example.test', 'editor')
        for email in ('missing-at', 'a@example.test\r\n', 'a@bad host.test', '<a@example.test>\n'):
            with self.assertRaises(ValueError):
                workspaces.invite(self.db, self.owner, self.wid, email, 'editor')
        for role in ('owner', '', None, 'administrator'):
            with self.assertRaises(ValueError):
                workspaces.invite(self.db, self.owner, self.wid, 'editor@example.test', role)
        for name in ('', ' ' * 5, 'a' * 101, 'unsafe\x00', 'unsafe\x7f'):
            with self.assertRaises(ValueError):
                workspaces.create(self.db, self.owner, name)
        self.assertEqual(workspaces.invites(self.db, self.owner, self.wid), [])

    def test_owner_immutable_and_admin_cannot_escalate(self):
        self.join('admin'); self.join('editor'); self.join('viewer')
        for actor in (self.owner, self.users['admin']):
            for role in (None, 'viewer', 'admin'):
                with self.assertRaises(PermissionError):
                    workspaces.update_member(self.db, actor, self.wid, self.owner, role)
        for role in (None, 'viewer', 'admin'):
            with self.assertRaises(PermissionError):
                workspaces.update_member(self.db, self.users['admin'], self.wid, self.users['admin'], role)
        with self.assertRaises(PermissionError):
            workspaces.update_member(self.db, self.users['admin'], self.wid, self.users['editor'], 'admin')
        with self.assertRaises(PermissionError):
            workspaces.invite(self.db, self.users['admin'], self.wid, 'other@example.test', 'admin')
        workspaces.update_member(self.db, self.users['admin'], self.wid, self.users['editor'], 'viewer')
        self.assertEqual(workspaces.require(self.db, self.users['editor'], self.wid)['role'], 'viewer')
        workspaces.update_member(self.db, self.users['admin'], self.wid, self.users['viewer'])
        with self.assertRaises(PermissionError):
            workspaces.require(self.db, self.users['viewer'], self.wid)
        workspaces.update_member(self.db, self.owner, self.wid, self.users['editor'], 'admin')
        self.assertEqual(workspaces.require(self.db, self.users['editor'], self.wid)['role'], 'admin')

    def test_admin_cannot_replace_or_revoke_pending_admin_invitation(self):
        self.join('admin')
        invitation = workspaces.invite(self.db, self.owner, self.wid, 'other@example.test', 'admin')
        with self.assertRaises(PermissionError):
            workspaces.invite(self.db, self.users['admin'], self.wid, 'other@example.test', 'viewer')
        with self.assertRaises(PermissionError):
            workspaces.revoke_invite(self.db, self.users['admin'], self.wid, invitation['id'])
        self.assertEqual(workspaces.accept(self.db, self.users['other'], invitation['token'], True)['role'], 'admin')

    def test_demotion_or_removal_invalidates_created_invitations(self):
        self.join('admin')
        invite = workspaces.invite(self.db, self.users['admin'], self.wid, 'editor@example.test', 'editor')
        workspaces.update_member(self.db, self.owner, self.wid, self.users['admin'], 'editor')
        with self.assertRaises(ValueError):
            workspaces.accept(self.db, self.users['editor'], invite['token'], True)
        workspaces.update_member(self.db, self.owner, self.wid, self.users['admin'], 'admin')
        invite2 = workspaces.invite(self.db, self.users['admin'], self.wid, 'editor@example.test', 'editor')
        workspaces.update_member(self.db, self.owner, self.wid, self.users['admin'])
        with self.assertRaises(ValueError):
            workspaces.accept(self.db, self.users['editor'], invite2['token'], True)

    def test_acceptance_rechecks_inviter_permission_even_if_revocation_bypassed(self):
        self.join('admin')
        invite = workspaces.invite(self.db, self.users['admin'], self.wid, 'editor@example.test', 'editor')
        with self.db() as c:
            c.execute("UPDATE workspace_members SET role='viewer' WHERE workspace=? AND uid=?", (self.wid, self.users['admin']))
        with self.assertRaises(ValueError):
            workspaces.accept(self.db, self.users['editor'], invite['token'], True)

    def test_limits_include_pending_invitations_and_replacement_keeps_one_slot(self):
        with patch.dict(os.environ, {'MAX_OWNED_WORKSPACES': '1'}):
            with self.assertRaisesRegex(ValueError, 'limit'):
                workspaces.create(self.db, self.owner, 'Over limit')
        with patch.dict(os.environ, {'MAX_WORKSPACE_MEMBERS': '2'}):
            one = workspaces.invite(self.db, self.owner, self.wid, 'editor@example.test', 'editor')
            with self.assertRaisesRegex(ValueError, 'limit'):
                workspaces.invite(self.db, self.owner, self.wid, 'viewer@example.test', 'viewer')
            replacement = workspaces.invite(self.db, self.owner, self.wid, 'editor@example.test', 'viewer')
            with self.assertRaises(ValueError):
                workspaces.accept(self.db, self.users['editor'], one['token'], True)
            self.assertEqual(workspaces.accept(self.db, self.users['editor'], replacement['token'], True)['role'], 'viewer')
            with self.assertRaisesRegex(ValueError, 'limit'):
                workspaces.invite(self.db, self.owner, self.wid, 'viewer@example.test', 'viewer')

    def test_simultaneous_acceptance_consumes_once(self):
        invite = workspaces.invite(self.db, self.owner, self.wid, 'editor@example.test', 'editor')
        def consume(_):
            try:
                workspaces.accept(self.db, self.users['editor'], invite['token'], True)
                return True
            except ValueError:
                return False
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(consume, range(4))), 1)
        with self.db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM workspace_members WHERE workspace=?', (self.wid,)).fetchone()[0], 2)

    def test_scoped_factory_revalidates_after_membership_revocation(self):
        self.join('editor')
        factory = workspaces.scoped_db(self.db, self.users['editor'], self.wid, 'content.write')
        self.scoped_write(factory)
        workspaces.update_member(self.db, self.owner, self.wid, self.users['editor'], 'viewer')
        denied = factory()
        with self.assertRaises(PermissionError):
            with denied:
                denied.execute('INSERT INTO scoped_mutations VALUES(?,?)', (uuid.uuid4().hex, self.wid))
        self.assertTrue(denied.closed)
        with self.db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM scoped_mutations').fetchone()[0], 1)

    def test_scoped_factory_commit_rollback_and_direct_execute(self):
        self.join('editor')
        factory = workspaces.scoped_db(self.db, self.users['editor'], self.wid, 'content.write')
        c = factory()
        try:
            c.execute('INSERT INTO scoped_mutations VALUES(?,?)', ('first', self.wid))
            c.commit()
            c.execute('INSERT INTO scoped_mutations VALUES(?,?)', ('rolled-back', self.wid))
            c.rollback()
            c.executescript('BEGIN IMMEDIATE; SELECT 1')
            self.assertEqual(c.dialect, 'sqlite')
            c.commit()
            workspaces.update_member(self.db, self.owner, self.wid, self.users['editor'])
            with self.assertRaises(PermissionError):
                c.execute('INSERT INTO scoped_mutations VALUES(?,?)', ('forbidden', self.wid))
            self.assertTrue(c.closed)
        finally:
            c.close()
        with self.db() as check:
            self.assertEqual(check.execute('SELECT id FROM scoped_mutations').fetchall(), [('first',)])

    def test_scoped_factory_exception_rolls_back_and_releases_lock(self):
        factory = workspaces.scoped_db(self.db, self.owner, self.wid, 'content.write')
        with self.assertRaisesRegex(ValueError, 'abort'):
            with factory() as c:
                c.execute('INSERT INTO scoped_mutations VALUES(?,?)', ('discard', self.wid))
                raise ValueError('abort')
        self.scoped_write(factory)
        with self.db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM scoped_mutations').fetchone()[0], 1)

    def test_scoped_factory_revalidates_session_and_selected_workspace(self):
        session = self.sessions['owner']
        workspaces.switch(self.db, self.owner, session, self.wid)
        factory = workspaces.scoped_db(self.db, self.owner, self.wid, 'content.write', session)
        self.scoped_write(factory)
        workspaces.switch(self.db, self.owner, session, self.owner)
        with self.assertRaisesRegex(PermissionError, 'workspace changed'):
            self.scoped_write(factory)
        workspaces.switch(self.db, self.owner, session, self.wid)
        with self.db() as c:
            c.execute('DELETE FROM sessions WHERE token=?', (session,))
        with self.assertRaisesRegex(PermissionError, 'active account session'):
            self.scoped_write(factory)
        with self.db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM scoped_mutations').fetchone()[0], 1)


if __name__ == '__main__':
    unittest.main()
