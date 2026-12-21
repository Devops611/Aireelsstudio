"""Real workspace/SQLite model registry tests; provider HTTP is a local fixture."""
import concurrent.futures
import copy
import json
import os
import stat
import threading
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet

import model_connections as models
import model_providers
import workspaces
from test_workspaces import WorkspaceFixture


MESSAGES = [{'role': 'system', 'content': 'Return a short useful reply.'},
            {'role': 'user', 'content': 'A private planning topic.'}]
STORY = json.dumps({'scenes': [{'narration': 'Keep one useful idea.', 'transition': 'fade', 'visual': 'orbit'}]})


class ModelFixture(WorkspaceFixture):
    def setUp(self):
        super().setUp()
        settings = patch.dict(os.environ, {'MODEL_CONNECTION_KEY': Fernet.generate_key().decode(),
            'STUDIO_STATE': str(self.root), 'STUDIO_ENV': 'development', 'MODEL_ALLOWED_ORIGINS': ''})
        settings.start()
        self.addCleanup(settings.stop)
        models.init(self.db)
        for role in ('admin', 'editor', 'viewer'):
            self.join(role)
        for role in ('owner', 'admin', 'editor', 'viewer'):
            workspaces.switch(self.db, self.users[role], self.sessions[role], self.wid)
        workspaces.switch(self.db, self.users['other'], self.sessions['other'], self.users['other'])
        network = patch('model_providers.request_json', side_effect=AssertionError('Provider network is forbidden'))
        self.transport = network.start()
        self.addCleanup(network.stop)

    def save(self, data=None, role='owner', workspace=None):
        return models.save_connection(self.db, self.users[role], workspace or self.wid,
            data or {'name': 'My text model', 'transport': 'direct', 'adapter': 'openai',
                     'base_url': 'https://model.example.test/v1', 'model': 'fixture-model',
                     'api_key': 'fixture-private-key'}, session_hash=self.sessions[role], root=self.root)

    def list_models(self, role='owner', workspace=None):
        return models.list_connections(self.db, self.users[role], workspace or self.wid,
                                       session_hash=self.sessions[role], root=self.root)

    def route(self, role='owner', workspace=None):
        return models.route(self.db, self.users[role], workspace or self.wid, session_hash=self.sessions[role])

    def select(self, connection, role='owner'):
        current = self.route(role)
        return models.set_route(self.db, self.users[role], self.wid,
            {'connection_id': connection['id'], 'connection_revision': connection['revision'],
             'expected_revision': current['revision']}, session_hash=self.sessions[role])

    def bound(self, role='editor', request=None):
        current = self.route(role)
        request = request if request is not None else {
            'model_route_revision': current['revision'],
            'model_connection_revision': current['connection_revision']}
        return models.bind(self.db, self.users[role], self.wid, request,
                           session_hash=self.sessions[role], root=self.root)

    def action(self, connection, action, role='owner', **extra):
        return models.action(self.db, self.users[role], self.wid,
            {'id': connection['id'], 'expected_revision': connection['revision'], 'action': action, **extra},
            session_hash=self.sessions[role], root=self.root)

    def reply(self, text='A complete useful reply.'):
        return {'choices': [{'message': {'content': text}, 'finish_reason': 'stop'}]}


class ModelConnectionTests(ModelFixture):
    def test_initializer_is_additive_and_preserves_encrypted_records(self):
        connection = self.save()
        with self.db() as c:
            before = c.execute('SELECT secret FROM model_connections WHERE id=?', (connection['id'],)).fetchone()[0]
        models.init(self.db)
        models.init(self.db)
        with self.db() as c:
            self.assertEqual(c.execute('SELECT secret FROM model_connections WHERE id=?', (connection['id'],)).fetchone()[0], before)
            if c.dialect == 'sqlite':
                self.assertEqual(len(c.execute('PRAGMA table_info(users)').fetchall()), 4)
                self.assertEqual(len(c.execute('PRAGMA table_info(sessions)').fetchall()), 3)
                tables = {row[0] for row in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'model_%'")}
            else:
                for table, expected in (('users', 4), ('sessions', 3)):
                    count = c.execute('SELECT count(*) FROM information_schema.columns WHERE table_schema=current_schema() AND table_name=?',
                                      (table,)).fetchone()[0]
                    self.assertEqual(count, expected)
                tables = {row[0] for row in c.execute('SELECT table_name FROM information_schema.tables WHERE table_schema=current_schema() AND table_name LIKE ?', ('model_%',))}
        self.assertEqual(tables, {'model_connections', 'model_routes', 'model_bridge_jobs'})

    def test_keys_are_encrypted_bound_and_absent_from_public_records_and_provenance(self):
        connection = self.save()
        self.select(connection)
        generate, metadata, check = self.bound()
        self.transport.return_value = self.reply()
        self.transport.side_effect = None
        self.assertEqual(generate(MESSAGES), 'A complete useful reply.')
        self.assertEqual(self.transport.call_args.args[2]['Authorization'], 'Bearer fixture-private-key')
        with self.db() as c:
            stored = dict(zip(models.CONNECTION_COLUMNS, c.execute(
                'SELECT ' + ','.join(models.CONNECTION_COLUMNS) + ' FROM model_connections WHERE id=?', (connection['id'],)).fetchone()))
        self.assertNotIn(b'fixture-private-key', bytes(stored['secret']))
        for value in (connection, self.list_models('viewer'), self.route('viewer'), metadata, check()):
            serialized = json.dumps(value)
            self.assertNotIn('fixture-private-key', serialized)
            self.assertNotIn('api_key', serialized)
            self.assertNotIn('secret', value if isinstance(value, dict) else {})
        self.assertTrue(connection['key_set'])

    def test_roles_separate_settings_read_and_generation(self):
        owner = self.save()
        self.select(owner)
        admin = self.save({'name': 'Admin model', 'adapter': 'openai', 'transport': 'direct',
                           'base_url': 'https://model.example.test/v1', 'model': 'another'}, role='admin')
        self.assertEqual(len(self.list_models('viewer')), 2)
        for role in ('viewer', 'editor'):
            with self.subTest(role=role), self.assertRaises(PermissionError):
                self.save(role=role)
            with self.assertRaises(PermissionError):
                self.action(owner, 'disable', role=role)
            with self.assertRaises(PermissionError):
                self.select(admin, role=role)
        with self.assertRaises(PermissionError):
            self.bound('viewer')
        self.transport.side_effect = None
        self.transport.return_value = self.reply()
        self.assertEqual(self.bound('editor')[0](MESSAGES), 'A complete useful reply.')

    def test_cross_workspace_ids_and_missing_session_do_not_grant_access(self):
        connection = self.save()
        with self.assertRaises(PermissionError):
            self.list_models('other')
        with self.assertRaises(models.ModelConnectionError):
            models.action(self.db, self.users['other'], self.users['other'],
                {'id': connection['id'], 'expected_revision': 1, 'action': 'test'},
                session_hash=self.sessions['other'], root=self.root)
        with self.assertRaises(PermissionError):
            models.list_connections(self.db, self.owner, self.wid, session_hash=None)
        self.transport.assert_not_called()

    def test_update_keeps_blank_key_until_explicit_clear_and_rejects_stale_revision(self):
        saved = self.save()
        for change in ({'name': 'Renamed'}, {'api_key': ''}):
            saved = self.save({'id': saved['id'], 'expected_revision': saved['revision'], **change})
            self.assertTrue(saved['key_set'])
        with self.assertRaises(models.ModelConnectionError):
            self.save({'id': saved['id'], 'expected_revision': 1, 'clear_api_key': True})
        self.assertTrue(self.list_models()[0]['key_set'])
        cleared = self.save({'id': saved['id'], 'expected_revision': saved['revision'], 'clear_api_key': True})
        self.assertFalse(cleared['key_set'])
        for changes in ({'expected_revision': True}, {'expected_revision': '4'},
                        {'expected_revision': 4, 'clear_api_key': 'yes'},
                        {'expected_revision': 4, 'clear_api_key': True, 'api_key': 'new-secret'}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.save({'id': saved['id'], **changes})

    def test_route_revision_unset_and_disable_have_no_silent_fallback(self):
        self.assertEqual(self.route(), {'revision': 0, 'connection_id': None,
                                      'connection_revision': None, 'connection': None})
        saved = self.save()
        selected = self.select(saved)
        generate, _, _ = self.bound()
        with self.assertRaises(models.ModelConnectionError):
            self.bound(request={'model_route_revision': 0, 'model_connection_revision': 1})
        disabled = self.action(saved, 'disable')['connection']
        with self.assertRaises(models.ModelConnectionError):
            generate(MESSAGES)
        self.assertEqual(self.route()['connection_id'], saved['id'])
        self.assertFalse(self.route()['connection']['enabled'])
        enabled = self.save({'id': saved['id'], 'expected_revision': disabled['revision'], 'enabled': True})
        self.select(enabled)
        current = self.route()
        unset = models.set_route(self.db, self.owner, self.wid,
            {'connection_id': None, 'expected_revision': current['revision']}, session_hash=self.sessions['owner'])
        self.assertGreater(unset['revision'], selected['revision'])
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'unrelated-server-key', 'OPENAI_MODEL': 'other'}), \
             self.assertRaises(models.ModelConnectionError):
            self.bound()
        self.transport.assert_not_called()

    def test_discovery_and_director_test_are_explicit_distinct_revision_evidence(self):
        saved = self.save()
        self.list_models()
        self.route()
        self.transport.assert_not_called()
        self.transport.side_effect = None
        self.transport.return_value = {'data': [{'id': 'fixture-model'}, {'id': 'another'}]}
        discovered = self.action(saved, 'discover')['connection']
        self.assertEqual(discovered['discovery']['status'], 'passed')
        self.assertEqual(discovered['test']['status'], 'never')
        self.assertEqual(discovered['discovery']['models'], [{'id': 'another'}, {'id': 'fixture-model'}])
        self.transport.return_value = self.reply(STORY)
        tested = self.action(discovered, 'test')['connection']
        self.assertEqual(tested['test']['status'], 'passed')
        self.assertEqual(tested['test']['revision'], saved['revision'])
        changed = self.save({'id': saved['id'], 'expected_revision': saved['revision'], 'model': 'other-model'})
        self.assertEqual(changed['test']['status'], 'never')
        self.assertEqual(changed['discovery']['models'], [])
        self.assertIsNone(changed['test']['checked_at'])

    def test_invalid_director_output_or_provider_error_is_recorded_without_secret_echo(self):
        saved = self.save()
        for reply in (self.reply('This is not a JSON storyboard'),
                      self.reply(STORY.replace('Keep one useful idea.', 'fixture-private-key'))):
            self.transport.side_effect = None
            self.transport.return_value = reply
            evidence = self.action(saved, 'test')['connection']['test']
            self.assertEqual(evidence['status'], 'failed')
            self.assertNotIn('fixture-private-key', json.dumps(evidence))
        self.transport.side_effect = RuntimeError('private upstream dump fixture-private-key')
        failed = self.action(saved, 'test')['connection']['test']
        self.assertEqual(failed['code'], 'provider_failed')
        self.assertNotIn('private upstream dump', json.dumps(self.list_models()))

    def test_config_change_during_provider_call_cannot_accept_result_or_stale_evidence(self):
        saved = self.save()
        self.select(saved)
        generate, _, _ = self.bound()
        def change_during_call(*args, **kwargs):
            self.save({'id': saved['id'], 'expected_revision': saved['revision'], 'model': 'changed-model'})
            return self.reply()
        self.transport.side_effect = change_during_call
        with self.assertRaisesRegex(models.ModelConnectionError, 'connection changed'):
            generate(MESSAGES)
        self.assertEqual(self.transport.call_count, 1)
        with self.assertRaises(models.ModelConnectionError):
            generate(MESSAGES)
        self.assertEqual(self.transport.call_count, 1)
        latest = self.list_models()[0]
        def change_during_test(*args, **kwargs):
            self.save({'id': latest['id'], 'expected_revision': latest['revision'], 'name': 'Changed again'})
            return self.reply(STORY)
        self.transport.side_effect = change_during_test
        with self.assertRaises(models.ModelConnectionError):
            self.action(latest, 'test')
        self.assertEqual(self.list_models()[0]['test']['status'], 'never')

    def test_role_and_session_revocation_are_rechecked_after_network_without_db_lock(self):
        saved = self.save()
        self.select(saved)
        generate = self.bound('editor')[0]
        def remove_member(*args, **kwargs):
            workspaces.update_member(self.db, self.owner, self.wid, self.users['editor'])
            return self.reply()
        self.transport.side_effect = remove_member
        with self.assertRaises(PermissionError):
            generate(MESSAGES)
        self.assertEqual(self.transport.call_count, 1)
        owner_generate = self.bound('owner')[0]
        def remove_session(*args, **kwargs):
            with self.db() as c:
                c.execute('DELETE FROM sessions WHERE token=?', (self.sessions['owner'],))
            return self.reply()
        self.transport.side_effect = remove_session
        with self.assertRaises(PermissionError):
            owner_generate(MESSAGES)

    def test_final_snapshot_check_runs_inside_caller_transaction_and_rolls_back_stale_write(self):
        saved = self.save()
        self.select(saved)
        _, _, check = self.bound()
        scoped = workspaces.scoped_db(self.db, self.users['editor'], self.wid, 'content.write', self.sessions['editor'])
        with scoped() as c:
            check(c)
            c.execute('INSERT INTO scoped_mutations VALUES(?,?)', ('first-plan', self.wid))
        self.save({'id': saved['id'], 'expected_revision': saved['revision'], 'name': 'Changed'})
        with self.assertRaises(models.ModelConnectionError), scoped() as c:
            c.execute('INSERT INTO scoped_mutations VALUES(?,?)', ('stale-plan', self.wid))
            check(c)
        with self.db() as c:
            self.assertEqual(c.execute('SELECT id FROM scoped_mutations').fetchall(), [('first-plan',)])

    def test_ciphertext_binding_and_wrong_master_key_fail_without_readback(self):
        first = self.save()
        second = self.save({'name': 'Another', 'adapter': 'openai', 'transport': 'direct',
            'base_url': 'https://model.example.test/v1', 'model': 'different', 'api_key': 'other-private-key'})
        with self.db() as c:
            secret = c.execute('SELECT secret FROM model_connections WHERE id=?', (first['id'],)).fetchone()[0]
            c.execute('UPDATE model_connections SET secret=? WHERE id=?', (secret, second['id']))
        self.select(second)
        with self.assertRaisesRegex(models.ModelConnectionError, 'cannot be read'):
            self.bound()[0](MESSAGES)
        self.select(first)
        with patch.dict(os.environ, {'MODEL_CONNECTION_KEY': Fernet.generate_key().decode()}), \
             self.assertRaises(models.ModelConnectionError):
            self.bound()[0](MESSAGES)
        self.transport.assert_not_called()

    def test_private_local_key_lifecycle_and_production_key_requirement(self):
        with patch.dict(os.environ, {'MODEL_CONNECTION_KEY': '', 'STUDIO_ENV': 'production'}):
            with self.assertRaises(models.ModelConnectionError):
                self.save()
        self.assertEqual(self.list_models(), [])
        with patch.dict(os.environ, {'MODEL_CONNECTION_KEY': '', 'STUDIO_ENV': 'development'}):
            saved = self.save()
            key = self.root / 'model-connections.key'
            self.assertEqual(stat.S_IMODE(key.stat().st_mode), 0o600)
            original = key.read_bytes()
            self.assertEqual(self.list_models()[0]['id'], saved['id'])
            self.assertEqual(key.read_bytes(), original)
            key.chmod(0o644)
            with self.assertRaises(models.ModelConnectionError):
                self.save({'id': saved['id'], 'expected_revision': saved['revision'], 'name': 'Bad perms'})
            key.chmod(0o600)
            key.unlink()
            with self.assertRaises(models.ModelConnectionError):
                self.save({'id': saved['id'], 'expected_revision': saved['revision'], 'name': 'Lost key'})
            self.assertFalse(key.exists())
            source = self.root / 'separate-key'
            source.write_bytes(original)
            source.chmod(0o600)
            key.symlink_to(source)
            with self.assertRaises(models.ModelConnectionError):
                self.save({'id': saved['id'], 'expected_revision': saved['revision'], 'name': 'Linked key'})

    def test_per_process_call_gate_releases_on_success_error_and_busy(self):
        saved = self.save()
        self.select(saved)
        generate = self.bound()[0]
        arrived = threading.Barrier(3)
        release = threading.Event()
        def blocked(*args, **kwargs):
            arrived.wait(timeout=5)
            release.wait(timeout=5)
            return self.reply()
        self.transport.side_effect = blocked
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            pending = [pool.submit(generate, MESSAGES) for _ in range(2)]
            try:
                arrived.wait(timeout=5)
                with self.assertRaises(models.ModelConnectionError) as caught:
                    generate(MESSAGES)
                self.assertEqual(caught.exception.code, 'model_busy')
                self.assertEqual(self.transport.call_count, 2)
            finally:
                release.set()
            self.assertEqual([task.result(timeout=5) for task in pending], ['A complete useful reply.'] * 2)
        self.transport.side_effect = model_providers.ModelProviderError('request_timeout')
        with self.assertRaises(models.ModelConnectionError) as caught:
            generate(MESSAGES)
        self.assertEqual(caught.exception.code, 'request_timeout')
        self.assertEqual(self.transport.call_count, 3)  # No inference retry.
        self.transport.side_effect = None
        self.transport.return_value = self.reply()
        self.assertEqual(generate(MESSAGES), 'A complete useful reply.')

    def test_configuration_limits_and_delete_tombstone_keep_route_explicit(self):
        for index in range(models.MAX_CONNECTIONS):
            self.save({'name': 'Model ' + str(index), 'transport': 'direct', 'adapter': 'openai',
                       'base_url': 'https://model.example.test/v1', 'model': 'fixture'})
        with self.assertRaises(models.ModelConnectionError):
            self.save()
        first = self.list_models()[0]
        self.select(first)
        deleted = self.action(first, 'delete')
        self.assertEqual(deleted, {'deleted': True, 'id': first['id']})
        self.assertEqual(len(self.list_models()), models.MAX_CONNECTIONS - 1)
        self.assertEqual(self.route()['connection_id'], first['id'])
        self.assertFalse(self.route()['connection']['enabled'])
        with self.assertRaises(models.ModelConnectionError):
            self.bound()


if __name__ == '__main__':
    unittest.main()
