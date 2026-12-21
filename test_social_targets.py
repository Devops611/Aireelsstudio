"""Real SQLite authorization/target tests with controlled provider responses.

Every external request is replaced by a fixture. Reentrant response hooks place
disconnects, refreshes and generation changes inside the network race window.
"""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.parse
import uuid

from cryptography.fernet import Fernet
import database
from provider_common import ProviderError, ProviderTransportError
import social


NOW = 1800000000
OWNER = 'a' * 32
OTHER = 'b' * 32


class FixtureTransport:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []
        self.markers = 0
        self.armed = False

    def mark_write(self):
        if self.armed:
            raise AssertionError('Write marker was reused without a request')
        self.markers += 1
        self.armed = True

    def json(self, method, url, **kwargs):
        if method not in ('GET', 'HEAD'):
            if not self.armed:
                raise AssertionError('External effect was not fenced')
            self.armed = False
        self.calls.append((method, url, kwargs))
        if not self.replies:
            raise AssertionError('Unexpected provider request')
        reply = self.replies.pop(0)
        if callable(reply):
            reply = reply()
        if isinstance(reply, BaseException):
            raise reply
        return {'status': 200, 'headers': {}, 'data': reply}


def page(identifier='100', token='page-private', tasks=None, **extra):
    return {'id': identifier, 'name': 'Studio Page', 'access_token': token,
            'tasks': ['CREATE_CONTENT'] if tasks is None else tasks, **extra}


class SocialTargetsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'social.sqlite'
        env = {'DATABASE_URL': '', 'SOCIAL_TOKEN_KEY': Fernet.generate_key().decode(),
               'PUBLIC_ORIGIN': 'https://studio.example.test', 'ENABLE_LIVE_PUBLISH': '0'}
        for provider in social.PROVIDERS:
            env[provider.upper() + '_CLIENT_ID'] = 'fixture-client'
            env[provider.upper() + '_CLIENT_SECRET'] = 'fixture-client-secret'
        settings = patch.dict(os.environ, env)
        settings.start(); self.addCleanup(settings.stop)
        clock = patch('social.time.time', return_value=NOW)
        self.clock = clock.start(); self.addCleanup(clock.stop)
        network = patch('social.Transport', side_effect=AssertionError('Unmocked network is prohibited'))
        network.start(); self.addCleanup(network.stop)
        self.db = lambda: database.connect(self.path)
        social.init(self.db)

    def save_connection(self, provider='linkedin', uid=OWNER, token=None, created=NOW,
                        generation=None):
        value = token if token is not None else {'access_token': 'member-private', 'expires_in': 3600}
        encrypted = social.vault().encrypt(json.dumps(value).encode())
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            c.execute('INSERT INTO social_connections VALUES(?,?,?,?) '
                      'ON CONFLICT(uid,provider) DO UPDATE SET token=excluded.token,created=excluded.created',
                      (uid, provider, encrypted, created))
            old = social._generation(c, uid, provider)
            if generation is not None:
                c.execute('UPDATE social_connection_meta SET generation=?,refresh_lease=?,refresh_until=0 '
                          'WHERE uid=? AND provider=?', (generation, '', uid, provider))
        return generation or old

    def expired(self, provider='linkedin', **kwargs):
        token = {'access_token': 'expired-private', 'refresh_token': 'old-refresh-private', 'expires_in': 3600}
        token.update(kwargs)
        return self.save_connection(provider, token=token, created=NOW - 3600)

    def read_token(self, provider='linkedin', uid=OWNER):
        with self.db() as c:
            row = c.execute('SELECT token,created FROM social_connections WHERE uid=? AND provider=?',
                            (uid, provider)).fetchone()
        return (social._decode(row[0]), row[1], bytes(row[0])) if row else None

    def meta(self, provider='linkedin', uid=OWNER):
        with self.db() as c:
            return c.execute('SELECT generation,refresh_lease,refresh_until FROM social_connection_meta '
                             'WHERE uid=? AND provider=?', (uid, provider)).fetchone()

    def linkedin(self, uid=OWNER, subject='member_123', **extra):
        self.save_connection(uid=uid)
        return social.discover(self.db, uid, 'linkedin', FixtureTransport([
            {'sub': subject, 'name': 'Test Member', **extra}]))[0]

    def oauth_query(self, provider='linkedin', uid=OWNER):
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(social.start(self.db, uid, provider)).query)
        return {'state': query['state'], 'code': ['fixture-code']}

    def test_init_preserves_old_schema_and_existing_encrypted_tokens(self):
        path = Path(self.temp.name) / 'legacy.sqlite'
        db = lambda: database.connect(path)
        blob = social.vault().encrypt(json.dumps({'access_token': 'legacy-private'}).encode())
        with db() as c:
            c.execute('CREATE TABLE social_states(state TEXT PRIMARY KEY,uid TEXT,provider TEXT,verifier TEXT,expires INTEGER)')
            c.execute('CREATE TABLE social_connections(uid TEXT,provider TEXT,token BLOB,created INTEGER,PRIMARY KEY(uid,provider))')
            c.execute('INSERT INTO social_connections VALUES(?,?,?,?)', (OWNER, 'linkedin', blob, NOW))
        social.init(db); social.init(db)
        self.assertEqual(social.connection(db, OWNER, 'linkedin')[0], 'legacy-private')
        with db() as c:
            self.assertEqual(len(c.execute('PRAGMA table_info(social_connections)').fetchall()), 4)
            self.assertEqual(len(c.execute('PRAGMA table_info(social_states)').fetchall()), 5)
            self.assertEqual(c.execute('SELECT token FROM social_connections').fetchone()[0], blob)

    def test_linkedin_author_is_built_only_from_authenticated_subject(self):
        target = self.linkedin(author='urn:li:person:attacker', organization='999')
        resolved, token = social.destination(self.db, OWNER, 'linkedin', target['id'], credentials=True)
        self.assertEqual(resolved['author'], 'urn:li:person:member_123')
        self.assertEqual(resolved['kind'], 'person')
        self.assertEqual(token, 'member-private')
        public = json.dumps({'targets': social.targets(self.db, OWNER), 'status': social.status(self.db, OWNER)})
        self.assertNotIn('member-private', public)
        self.assertNotIn('urn:li:person:', public)
        for supplied in ('member_123', 'urn:li:person:member_123', 'f' * 32, None):
            with self.assertRaises(ProviderError):
                social.destination(self.db, OWNER, 'linkedin', supplied)

    def test_target_ids_and_credentials_are_scoped_to_workspace_and_provider(self):
        own = self.linkedin()
        other = self.linkedin(uid=OTHER)
        self.assertNotEqual(own['id'], other['id'])
        self.assertEqual(len(social.targets(self.db, OWNER)), 1)
        for uid, provider, target in ((OTHER, 'linkedin', own['id']),
                                      (OWNER, 'facebook', own['id']),
                                      (OWNER, 'linkedin', other['id'])):
            with self.assertRaises(ProviderError):
                social.destination(self.db, uid, provider, target, credentials=True)

    def test_generation_change_invalidates_saved_approvals_even_after_rediscovery(self):
        target = self.linkedin()
        old_generation = self.meta()[0]
        new_generation = uuid.uuid4().hex
        self.save_connection(generation=new_generation)
        self.assertFalse(social.targets(self.db, OWNER)[0]['current'])
        with self.assertRaises(ProviderError):
            social.destination(self.db, OWNER, 'linkedin', target['id'], expected_generation=old_generation)
        refreshed = social.discover(self.db, OWNER, 'linkedin', FixtureTransport([{'sub': 'member_123'}]))[0]
        self.assertEqual(refreshed['id'], target['id'])
        with self.assertRaises(ProviderError):
            social.destination(self.db, OWNER, 'linkedin', target['id'], expected_generation=old_generation)
        self.assertEqual(social.destination(self.db, OWNER, 'linkedin', target['id'],
                         expected_generation=new_generation)['generation'], new_generation)

    def test_expired_destination_verification_blocks_credentials(self):
        target = self.linkedin()
        with self.db() as c:
            c.execute('UPDATE social_targets SET verified_at=? WHERE id=?', (NOW - social.TARGET_TTL, target['id']))
        self.assertFalse(social.targets(self.db, OWNER)[0]['current'])
        with self.assertRaises(ProviderError):
            social.destination(self.db, OWNER, 'linkedin', target['id'], credentials=True)

    def test_page_permissions_filter_and_page_credentials_are_encrypted(self):
        self.save_connection('facebook')
        rows = [page(), page('101', tasks=['ANALYZE']), page('102', tasks='MANAGE'),
                page('103', token=''), page('bad-id'), page('104', tasks=['PROFILE_PLUS_CREATE_CONTENT'])]
        result = social.discover(self.db, OWNER, 'facebook', FixtureTransport([{'data': rows}]))
        self.assertEqual({r['external_id'] for r in result}, {'100', '104'})
        with self.db() as c:
            stored = c.execute('SELECT secret,details FROM social_targets WHERE uid=? AND provider=?',
                               (OWNER, 'facebook')).fetchall()
        self.assertTrue(all(b'page-private' not in bytes(row[0]) and 'page-private' not in row[1] for row in stored))
        self.assertEqual(json.loads(social.vault().decrypt(bytes(stored[0][0])))['access_token'], 'page-private')
        self.assertEqual(social.destination(self.db, OWNER, 'facebook', result[0]['id'], credentials=True)[1], 'page-private')
        self.assertNotIn('page-private', json.dumps(result))

    def test_instagram_uses_linked_professional_account_and_page_token(self):
        self.save_connection('instagram')
        rows = [page(), page('101', instagram_business_account={'id': '700', 'username': 'studio'}),
                page('102', tasks=['ANALYZE'], instagram_business_account={'id': '701'})]
        result = social.discover(self.db, OWNER, 'instagram', FixtureTransport([{'data': rows}]))
        self.assertEqual([r['external_id'] for r in result], ['700'])
        resolved, token = social.destination(self.db, OWNER, 'instagram', result[0]['id'], credentials=True)
        self.assertEqual((resolved['id'], resolved['page_id'], resolved['login']), ('700', '101', 'facebook'))
        self.assertEqual(token, 'page-private')

    def test_pagination_rebuilds_official_url_and_never_uses_provider_next_url(self):
        self.save_connection('facebook')
        cursor = 'opaque&cursor?next=https://evil.invalid'
        transport = FixtureTransport([
            {'data': [page()], 'paging': {'next': 'https://evil.invalid/?access_token=secret', 'cursors': {'after': cursor}}},
            {'data': [page('101')]},
        ])
        result = social.discover(self.db, OWNER, 'facebook', transport)
        self.assertEqual(len(result), 2)
        self.assertEqual(len(transport.calls), 2)
        for method, url, kwargs in transport.calls:
            self.assertEqual(method, 'GET')
            self.assertEqual(urllib.parse.urlsplit(url).hostname, 'graph.facebook.com')
            self.assertNotIn('access_token=', url)
            self.assertEqual(kwargs['token'], 'member-private')
        self.assertEqual(urllib.parse.parse_qs(urllib.parse.urlsplit(transport.calls[1][1]).query)['after'], [cursor])

    def test_invalid_or_excessive_pagination_and_duplicates_do_not_replace_targets(self):
        self.save_connection('facebook')
        old = social.discover(self.db, OWNER, 'facebook', FixtureTransport([{'data': [page()]}]))
        bad_replies = [
            [{'data': [page('101')], 'paging': {'next': 'https://evil.invalid'}}],
            [{'data': [page('101')], 'paging': {'next': 'x', 'cursors': {'after': 'a' * 2001}}}],
            [{'data': [page('101'), page('101')]}],
            [{'data': [page(str(200 + i))], 'paging': {'next': 'x', 'cursors': {'after': str(i)}}} for i in range(5)],
        ]
        for replies in bad_replies:
            with self.subTest(replies=len(replies)), self.assertRaises(ProviderError):
                social.discover(self.db, OWNER, 'facebook', FixtureTransport(replies))
            self.assertEqual(social.targets(self.db, OWNER, 'facebook'), old)

    def test_confirmed_empty_discovery_revokes_old_destinations_only_in_scope(self):
        target = self.linkedin()
        other = self.linkedin(uid=OTHER)
        with self.assertRaises(ProviderError):
            social.discover(self.db, OWNER, 'linkedin', FixtureTransport([{}]))
        self.assertEqual(social.targets(self.db, OWNER), [])
        self.assertEqual(social.targets(self.db, OTHER)[0]['id'], other['id'])
        with self.assertRaises(ProviderError):
            social.destination(self.db, OWNER, 'linkedin', target['id'])

    def test_discovery_cannot_commit_after_connection_changes_during_read(self):
        self.save_connection()
        def reconnect():
            social.disconnect(self.db, OWNER, 'linkedin')
            self.save_connection(token={'access_token': 'new-private'})
            return {'sub': 'old_member'}
        with self.assertRaises(ProviderError):
            social.discover(self.db, OWNER, 'linkedin', FixtureTransport([reconnect]))
        self.assertEqual(social.targets(self.db, OWNER), [])
        self.assertEqual(self.read_token()[0]['access_token'], 'new-private')

    def test_refresh_rotates_token_once_and_preserves_generation(self):
        generation = self.expired()
        transport = FixtureTransport([{'access_token': 'fresh-private', 'refresh_token': 'rotated-private', 'expires_in': 7200}])
        self.assertEqual(social.connection(self.db, OWNER, 'linkedin', transport), ('fresh-private', generation))
        value, created, ciphertext = self.read_token()
        self.assertEqual((value['refresh_token'], created), ('rotated-private', NOW))
        self.assertNotIn(b'fresh-private', ciphertext)
        self.assertEqual(self.meta(), (generation, '', 0))
        self.assertEqual((transport.markers, len(transport.calls)), (1, 1))
        self.assertEqual(transport.calls[0][2]['form']['refresh_token'], 'old-refresh-private')
        self.assertEqual(social.connection(self.db, OWNER, 'linkedin', FixtureTransport([]))[0], 'fresh-private')

    def test_refresh_without_replacement_preserves_previous_refresh_token(self):
        self.expired()
        social.connection(self.db, OWNER, 'linkedin', FixtureTransport([{'access_token': 'fresh-private', 'expires_in': 3600}]))
        self.assertEqual(self.read_token()[0]['refresh_token'], 'old-refresh-private')

    def test_active_refresh_lease_prevents_second_external_refresh(self):
        self.expired()
        inner = FixtureTransport([])
        def during_refresh():
            with self.assertRaises(ProviderError):
                social.connection(self.db, OWNER, 'linkedin', inner)
            self.assertEqual(inner.calls, [])
            return {'access_token': 'fresh-private', 'expires_in': 3600}
        outer = FixtureTransport([during_refresh])
        social.connection(self.db, OWNER, 'linkedin', outer)
        self.assertEqual(len(outer.calls), 1)
        self.assertEqual(self.meta()[1:], ('', 0))

    def test_refresh_compare_and_swap_cannot_overwrite_newer_token(self):
        self.expired()
        def replace_token():
            self.save_connection(token={'access_token': 'newer-private', 'expires_in': 3600})
            return {'access_token': 'stale-private', 'expires_in': 3600}
        with self.assertRaises(ProviderError):
            social.connection(self.db, OWNER, 'linkedin', FixtureTransport([replace_token]))
        self.assertEqual(self.read_token()[0]['access_token'], 'newer-private')
        self.assertEqual(self.meta()[1:], ('', 0))

    def test_stale_refresh_cannot_clear_new_generation_lease(self):
        self.expired()
        new_generation = uuid.uuid4().hex
        def reconnect():
            self.save_connection(token={'access_token': 'reconnected-private'}, generation=new_generation)
            with self.db() as c:
                c.execute('UPDATE social_connection_meta SET refresh_lease=?,refresh_until=? WHERE uid=? AND provider=?',
                          ('new-lease', NOW + 80, OWNER, 'linkedin'))
            return {'access_token': 'stale-private', 'expires_in': 3600}
        with self.assertRaises(ProviderError):
            social.connection(self.db, OWNER, 'linkedin', FixtureTransport([reconnect]))
        self.assertEqual(self.meta(), (new_generation, 'new-lease', NOW + 80))
        self.assertEqual(self.read_token()[0]['access_token'], 'reconnected-private')

    def test_disconnect_during_refresh_cannot_resurrect_connection(self):
        self.expired()
        def revoke():
            social.disconnect(self.db, OWNER, 'linkedin')
            return {'access_token': 'stale-private', 'expires_in': 3600}
        with self.assertRaises(ProviderError):
            social.connection(self.db, OWNER, 'linkedin', FixtureTransport([revoke]))
        self.assertIsNone(self.read_token()); self.assertIsNone(self.meta())

    def test_expired_lease_cannot_commit_refresh_and_does_not_leave_lock(self):
        self.expired()
        def late():
            self.clock.return_value = NOW + 91
            return {'access_token': 'too-late-private', 'expires_in': 3600}
        with self.assertRaises(ProviderError):
            social.connection(self.db, OWNER, 'linkedin', FixtureTransport([late]))
        self.assertEqual(self.read_token()[0]['access_token'], 'expired-private')
        self.assertEqual(self.meta()[1:], ('', 0))

    def test_refresh_failures_and_missing_credentials_release_or_avoid_lease(self):
        self.expired()
        with patch.dict(os.environ, {'LINKEDIN_CLIENT_SECRET': ''}):
            with self.assertRaises(ProviderError):
                social.connection(self.db, OWNER, 'linkedin', FixtureTransport([]))
        self.assertEqual(self.meta()[1:], ('', 0))
        for reply in ({'error': 'private-detail'}, ProviderTransportError('Provider request failed.', uncertain=True)):
            with self.assertRaises((ProviderError, ProviderTransportError)):
                social.connection(self.db, OWNER, 'linkedin', FixtureTransport([reply]))
            self.assertEqual(self.meta()[1:], ('', 0))
            self.assertEqual(self.read_token()[0]['access_token'], 'expired-private')

    def test_expiry_missing_is_unknown_zero_is_expired_and_invalid_values_fail_closed(self):
        self.save_connection(token={'access_token': 'unknown-expiry'}, created=NOW - 1000000)
        self.assertEqual(social.connection(self.db, OWNER, 'linkedin', FixtureTransport([]))[0], 'unknown-expiry')
        self.save_connection(token={'access_token': 'expired', 'expires_in': 0})
        with self.assertRaises(ProviderError):
            social.connection(self.db, OWNER, 'linkedin', FixtureTransport([]))
        self.save_connection(token={'access_token': 'expired', 'expires_in': 0, 'refresh_token': 'r'})
        self.assertEqual(social.connection(self.db, OWNER, 'linkedin', FixtureTransport([
            {'access_token': 'refreshed', 'expires_in': 3600}]))[0], 'refreshed')
        for expiry in (-1, True, False, 'invalid', [], float('inf')):
            self.save_connection(token={'access_token': 'invalid-expiry', 'expires_in': expiry})
            with self.subTest(expiry=expiry), self.assertRaises(ProviderError):
                social.connection(self.db, OWNER, 'linkedin', FixtureTransport([]))

    def test_oauth_state_is_bound_to_workspace_provider_and_one_exchange(self):
        query = self.oauth_query()
        for uid, provider in ((OTHER, 'linkedin'), (OWNER, 'youtube')):
            with self.assertRaises(ValueError):
                social.callback(self.db, uid, provider, query)
        def during_exchange():
            with self.assertRaises(ValueError):
                social.callback(self.db, OWNER, 'linkedin', query)
            return {'access_token': 'authorized-private', 'expires_in': 3600}
        transport = FixtureTransport([during_exchange])
        with patch('social.Transport', return_value=transport):
            social.callback(self.db, OWNER, 'linkedin', query)
            with self.assertRaises(ValueError):
                social.callback(self.db, OWNER, 'linkedin', query)
        self.assertEqual((transport.markers, len(transport.calls)), (1, 1))
        self.assertEqual(self.read_token()[0]['access_token'], 'authorized-private')

    def test_oauth_reauthorization_rotates_generation_and_removes_old_targets(self):
        target = self.linkedin()
        old_generation = self.meta()[0]
        query = self.oauth_query()
        with patch('social.Transport', return_value=FixtureTransport([{'access_token': 'reauthorized-private'}])):
            social.callback(self.db, OWNER, 'linkedin', query)
        self.assertNotEqual(self.meta()[0], old_generation)
        self.assertEqual(social.targets(self.db, OWNER), [])
        with self.assertRaises(ProviderError):
            social.destination(self.db, OWNER, 'linkedin', target['id'], expected_generation=old_generation)

    def test_disconnect_during_claimed_oauth_exchange_cannot_resurrect_account(self):
        self.linkedin()
        query = self.oauth_query()
        def disconnect():
            with self.db() as c:
                verifier = c.execute('SELECT verifier FROM social_states WHERE state=?', (query['state'][0],)).fetchone()[0]
            self.assertTrue(verifier.startswith('claimed:'))
            social.disconnect(self.db, OWNER, 'linkedin')
            return {'access_token': 'cancelled-private'}
        with patch('social.Transport', return_value=FixtureTransport([disconnect])):
            with self.assertRaises(ProviderError):
                social.callback(self.db, OWNER, 'linkedin', query)
        self.assertIsNone(self.read_token()); self.assertIsNone(self.meta())
        self.assertEqual(social.targets(self.db, OWNER), [])
        with self.db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM social_states WHERE uid=?', (OWNER,)).fetchone()[0], 0)

    def test_oauth_failure_cannot_reuse_claimed_state_and_preserves_old_connection(self):
        self.save_connection()
        query = self.oauth_query()
        with patch('social.Transport', return_value=FixtureTransport([
                ProviderTransportError('Provider request failed.', uncertain=True)])):
            with self.assertRaises(ProviderTransportError):
                social.callback(self.db, OWNER, 'linkedin', query)
            with self.assertRaises(ValueError):
                social.callback(self.db, OWNER, 'linkedin', query)
        self.assertEqual(self.read_token()[0]['access_token'], 'member-private')

    def test_disconnect_clears_own_states_targets_and_tokens_only(self):
        self.linkedin(); self.linkedin(uid=OTHER)
        self.save_connection('youtube')
        self.oauth_query(); self.oauth_query(uid=OTHER); self.oauth_query('youtube')
        social.disconnect(self.db, OWNER, 'linkedin')
        self.assertIsNone(self.read_token()); self.assertIsNone(self.meta())
        self.assertEqual(social.targets(self.db, OWNER, 'linkedin'), [])
        self.assertIsNotNone(self.read_token(uid=OTHER)); self.assertIsNotNone(self.read_token('youtube'))
        with self.db() as c:
            states = set(c.execute('SELECT uid,provider FROM social_states').fetchall())
        self.assertEqual(states, {(OTHER, 'linkedin'), (OWNER, 'youtube')})

    def test_business_login_configuration_replaces_scopes(self):
        for provider in ('facebook','instagram'):
            with self.subTest(provider=provider),patch.dict(os.environ,{provider.upper()+'_LOGIN_CONFIG_ID':'123456789'}):
                url=social.start(self.db,OWNER,provider)
                parsed=urllib.parse.urlsplit(url);params=urllib.parse.parse_qs(parsed.query)
                self.assertEqual(parsed.hostname,'www.facebook.com')
                self.assertEqual(params['config_id'],['123456789'])
                self.assertEqual(params['response_type'],['code'])
                self.assertNotIn('scope',params)

    def test_invalid_business_configuration_creates_no_oauth_state(self):
        with patch.dict(os.environ,{'INSTAGRAM_LOGIN_CONFIG_ID':'123&scope=extra'}):
            with self.assertRaises(ValueError):social.start(self.db,OWNER,'instagram')
        with self.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM social_states').fetchone()[0],0)

    def test_bad_ciphertext_is_sanitized_and_never_returned(self):
        self.save_connection()
        with self.db() as c:
            c.execute('UPDATE social_connections SET token=? WHERE uid=?', (b'private-corrupt-token', OWNER))
        with self.assertRaises(ProviderError) as raised:
            social.connection(self.db, OWNER, 'linkedin')
        self.assertNotIn('private-corrupt-token', str(raised.exception))


if __name__ == '__main__':
    unittest.main()
