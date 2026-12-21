#!/usr/bin/env python3
"""Validate v2.1 schema, migration and publishing against temporary PostgreSQL.

Starts installed PostgreSQL binaries on loopback TCP with Unix sockets disabled.
Runs the publishing regressions through the real DB-API bridge in isolated schemas.
Migrates populated v2.1 and explicitly labeled older-schema SQLite fixtures.
Provider HTTP responses and media measurements are controlled fixtures. No real
video rendering, provider requests, account messages or production DSNs are used.
"""
from __future__ import annotations

import argparse
import concurrent.futures
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

NEW_TABLES = {'social_connection_meta', 'social_targets', 'publish_options', 'publish_delivery', 'publish_requests'}
LEGACY_TABLES = (
    'users', 'sessions', 'social_states', 'social_connections', 'publish_jobs',
    'metric_snapshots', 'agent_tasks', 'campaigns', 'campaign_tasks', 'brands',
    'billing_accounts', 'credit_ledger', 'credit_reservations', 'billing_events',
    'billing_invoices', 'billing_subscriptions', 'billing_checkouts',
    'render_jobs', 'render_workers', 'asset_archives',
)


def snapshot(factory, tables):
    from scripts import migrate_to_postgres as migration
    def encode(value):
        return {'bytes_hex': bytes(value).hex()} if isinstance(value, (bytes, memoryview)) else value
    with factory() as connection:
        return {table: sorted(json.dumps([encode(value) for value in row], sort_keys=True, ensure_ascii=False)
                              for row in connection.execute('SELECT * FROM ' + migration.quote_identifier(table)).fetchall())
                for table in tables}


def sqlite_factory(path):
    import database
    return lambda: database.Connection(sqlite3.connect(path), 'sqlite')


def media_fixture(path):
    return {'format': 'mp4', 'size': Path(path).stat().st_size, 'duration': 8.0, 'width': 1080,
            'height': 1920, 'fps': 30.0, 'video_codec': 'h264', 'audio_codec': 'aac',
            'pixel_format': 'yuv420p', 'field_order': 'progressive', 'audio_sample_rate': 48000,
            'audio_channels': 2, 'audio_profile': 'LC', 'audio_bit_rate': 192000}


def create_sqlite_fixtures(temporary, gateway):
    """Produce nonempty v2.1 control records, including encrypted checkpoints."""
    import account_security
    import audit
    import publishing
    import readiness
    import render_queue
    import social
    import workspaces
    from scripts import migrate_to_postgres as migration
    from scripts.publishing_pilot import SimulatedProviders, metadata, PLATFORMS

    state = temporary / 'sqlite-source-state'
    state.mkdir()
    source = state / 'accounts.sqlite'
    with patch.dict(os.environ, {'DATABASE_URL': '', 'STUDIO_STATE': str(state), 'ENABLE_LIVE_PUBLISH': '1'}), \
         patch.object(gateway, 'STATE', state), patch.object(gateway, 'DB', source), \
         patch.object(publishing, 'media_info', side_effect=media_fixture), \
         patch.object(publishing, 'optimize', side_effect=shutil.copyfile):
        gateway.init_all()
        owner = gateway.register('owner@postgres-fixture.test', 'A-local-migration-password')
        member = gateway.register('admin@postgres-fixture.test', 'A-local-migration-password')
        session_token = gateway.session(owner)
        session_hash = hashlib.sha256(session_token.encode()).hexdigest()
        workspace = workspaces.create(gateway.db, owner, 'PostgreSQL migration fixture')['id']
        invitation = workspaces.invite(gateway.db, owner, workspace, 'admin@postgres-fixture.test', 'admin')
        with gateway.db() as connection:
            connection.execute('UPDATE account_security SET email_verified=1,verified_at=? WHERE uid=?', (int(time.time()), member))
        workspaces.accept(gateway.db, member, invitation['token'], True)
        workspaces.invite(gateway.db, owner, workspace, 'pending@postgres-fixture.test', 'viewer')
        workspaces.switch(gateway.db, owner, session_hash, workspace)
        account_security.request_verification(gateway.db, owner, state)
        project = uuid.uuid4().hex
        video = state / workspace / 'projects' / project / 'video.mp4'
        video.parent.mkdir(parents=True)
        video.write_bytes(b'postgres-local-upload-fixture-' * 4096)
        remote = SimulatedProviders()
        target_ids = {}
        for provider in PLATFORMS:
            with gateway.db() as connection:
                connection.execute('INSERT INTO social_connections VALUES(?,?,?,?)',
                    (workspace, provider, social.vault().encrypt(json.dumps({'access_token': 'fixture-user-token', 'expires_in': 3600}).encode()), int(time.time())))
                social._generation(connection, workspace, provider)
            target_ids[provider] = social.discover(gateway.db, workspace, provider, transport=remote.factory(provider))[0]['id']
        body = {'project': project, 'providers': list(PLATFORMS), 'metadata': metadata(), 'targets': target_ids,
                'mode': 'now', 'consent': True}
        jobs = publishing.create(gateway.db, state, workspace, body, actor=member, idempotency_key='postgres-migration-batch-1')
        for _ in jobs:
            assert publishing.run_one(gateway.db, state, transport_factory=remote.factory)
        assert {job['status'] for job in publishing.list_jobs(gateway.db, workspace)} == {'processing'}
        scheduled = publishing.create(gateway.db, state, workspace,
            {'project': project, 'providers': ['facebook'], 'metadata': {'facebook': metadata()['facebook']},
             'targets': {'facebook': target_ids['facebook']}, 'mode': 'schedule', 'consent': True, 'due': int(time.time()) + 86400},
            actor=owner, idempotency_key='postgres-migration-scheduled-1')[0]
        draft = publishing.create(gateway.db, state, workspace,
            {'project': project, 'providers': ['twitter'], 'metadata': {'twitter': {'title': 'Unapproved draft'}},
             'targets': {}, 'mode': 'draft'}, actor=None, idempotency_key='postgres-migration-draft-1')[0]
        with gateway.db() as connection:
            connection.execute('BEGIN IMMEDIATE')
            # A real-valued epoch must not silently become BIGINT in migration.
            connection.execute('UPDATE publish_delivery SET lease_until=? WHERE job=?', (1797297999.125, scheduled))
            render_queue.enqueue(connection, workspace,
                {'id': uuid.uuid4().hex, 'title': 'No-render migration fixture', 'scenes': ['One'], 'storyboard': [], 'style': 'cinematic'})
        audit.record(gateway.db, owner, workspace, 'publishing.fixture', scheduled)
        readiness.run(gateway.db, state, owner, 'database')
        rows = snapshot(gateway.db, migration.TABLES)
        with gateway.db() as connection:
            assert all(connection.execute('SELECT count(*) FROM ' + migration.quote_identifier(table)).fetchone()[0] > 0
                       for table in NEW_TABLES)
        fixture = {'source': source, 'state': state, 'rows': rows, 'owner': owner, 'member': member,
                   'workspace': workspace, 'session_hash': session_hash, 'jobs': jobs, 'targets': target_ids,
                   'scheduled': scheduled, 'draft': draft, 'remote': remote,
                   'provider_fixture_calls': len(remote.calls)}

    # These are schema-shaped compatibility fixtures, not copies of production
    # databases and not claims of running the old release binaries.
    for label, tables in [('v20_shape', tuple(t for t in migration.TABLES if t not in NEW_TABLES)),
                          ('v19_shape', LEGACY_TABLES)]:
        path = temporary / (label + '.sqlite')
        with closing(sqlite3.connect(source)) as original, closing(sqlite3.connect(path)) as target:
            original.backup(target)
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute('PRAGMA foreign_keys=OFF')
            for table in reversed(migration.TABLES):
                if table not in tables:
                    connection.execute('DROP TABLE ' + migration.quote_identifier(table))
            # Older releases used uploading, with no durable provider checkpoint.
            connection.execute("UPDATE publish_jobs SET status='uploading' WHERE status='processing'")
            if label == 'v19_shape':
                for table in ('social_connections', 'publish_jobs', 'render_jobs'):
                    connection.execute('UPDATE ' + table + ' SET uid=? WHERE uid=?', (owner, workspace))
        fixture[label] = {'path': path, 'tables': tables, 'rows': snapshot(sqlite_factory(path), tables)}
    fixture['source_fingerprint'] = migration.fingerprint(source)
    return fixture


def migrate_fixtures(url, temporary, gateway):
    import psycopg
    from psycopg import sql
    import publishing
    import social
    import workspaces
    from scripts import migrate_to_postgres as migration

    fixture = create_sqlite_fixtures(temporary, gateway)
    results = {}
    sources = [('v21', fixture['source'], migration.TABLES, fixture['rows'])]
    sources += [(label, fixture[label]['path'], fixture[label]['tables'], fixture[label]['rows'])
                for label in ('v20_shape', 'v19_shape')]
    for label, source, source_tables, rows in sources:
        database_name = 'migration_' + label
        with psycopg.connect(url, autocommit=True) as admin:
            admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(database_name)))
        target_url = url.rsplit('/', 1)[0] + '/' + database_name
        original = migration.fingerprint(source)
        with patch.dict(os.environ, {'DATABASE_URL': target_url, 'ENABLE_LIVE_PUBLISH': '1'}), \
             patch.object(publishing, 'media_info', side_effect=media_fixture), \
             patch.object(publishing, 'optimize', side_effect=shutil.copyfile):
            dry = migration.migrate(source)
            assert not dry['applied'] and dry['source_files_unchanged']
            assert len(dry['target_tables_to_create']) == len(migration.TABLES)
            with gateway.db() as connection:
                assert connection.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema='public'").fetchone()[0] == 0
            applied = migration.migrate(source, apply=True)
            assert applied['applied'] and applied['source_files_unchanged'] and not applied['statuses_changed']
            assert set(applied['copied_rows']) == migration.TABLE_SET and len(applied['copied_rows']) == len(migration.TABLES)
            assert snapshot(gateway.db, source_tables) == rows, 'Migration changed stored values for ' + label
            with gateway.db() as connection:
                table_count = connection.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema='public'").fetchone()[0]
            assert table_count == len(migration.TABLES)
            try:
                migration.migrate(source, apply=True)
            except migration.MigrationError:
                pass
            else:
                raise AssertionError('Migration accepted an already populated destination')
            assert snapshot(gateway.db, source_tables) == rows
            result = {'source_kind': 'populated v2.1 SQLite fixture' if label == 'v21' else label.replace('_', '-') + ' SQLite fixture',
                      'source_table_count': len(source_tables), 'destination_table_count': table_count,
                      'dry_run_did_not_create_tables': True, 'apply': True, 'all_rows_exact_before_post_migration_checks': True,
                      'encrypted_bytes_exact': True, 'source_files_unchanged': migration.fingerprint(source) == original,
                      'statuses_unchanged_during_copy': True, 'repeat_apply_rejected': True,
                      'row_counts': applied['copied_rows'], 'copied_total': applied['copied_total']}
            if label == 'v21':
                remote = fixture['remote']
                restored = workspaces.resolve(gateway.db, fixture['owner'], fixture['session_hash'])
                assert restored['id'] == fixture['workspace']
                assert workspaces.require(gateway.db, fixture['member'], fixture['workspace'])['role'] == 'admin'
                for provider, target_id in fixture['targets'].items():
                    target, token = social.destination(gateway.db, fixture['workspace'], provider, target_id, credentials=True)
                    assert target['target_id'] == target_id and token.startswith('fixture-')
                with gateway.db() as connection:
                    assert connection.execute('SELECT lease_until FROM publish_delivery WHERE job=?', (fixture['scheduled'],)).fetchone()[0] == 1797297999.125
                before_calls = len(remote.calls)
                for _ in range(12):
                    records = {job['id']: job for job in publishing.list_jobs(gateway.db, fixture['workspace'])}
                    if all(records[jid]['status'] in ('published', 'uploaded_private') for jid in fixture['jobs']):
                        break
                    with gateway.db() as connection:
                        connection.execute("UPDATE publish_delivery SET next_poll=0 WHERE job IN (SELECT id FROM publish_jobs WHERE status='processing')")
                    assert publishing.run_one(gateway.db, fixture['state'], transport_factory=remote.factory)
                else:
                    raise AssertionError('Migrated checkpoints did not finish the controlled provider workflow')
                records = {job['id']: job for job in publishing.list_jobs(gateway.db, fixture['workspace'])}
                assert records[fixture['draft']]['status'] == 'draft'
                assert records[fixture['scheduled']]['status'] == 'queued'
                rediscovered = social.discover(gateway.db, fixture['workspace'], 'facebook', transport=remote.factory('facebook'))
                assert rediscovered[0]['id'] == fixture['targets']['facebook']
                social.disconnect(gateway.db, fixture['workspace'], 'facebook')
                try:
                    social.destination(gateway.db, fixture['workspace'], 'facebook', fixture['targets']['facebook'])
                except ValueError:
                    pass
                else:
                    raise AssertionError('Disconnected PostgreSQL destination remained usable')
                result['post_migration_checks'] = {
                    'workspace_session_and_admin_role_preserved': True, 'destination_credentials_decrypted': 4,
                    'fractional_lease_epoch_exact': True, 'checkpoint_jobs_completed_with_fixtures': 4,
                    'provider_results': {records[jid]['provider']: records[jid]['status'] for jid in fixture['jobs']},
                    'draft_and_future_schedule_preserved': True, 'rediscovery_retained_target_id': True,
                    'disconnect_fenced_destination': True, 'fixture_provider_calls_after_copy': len(remote.calls) - before_calls,
                    'real_provider_calls': 0,
                }
            else:
                # Recovery is deliberately explicit and happens after proving
                # that migration itself preserved every original row/status.
                publishing.init(gateway.db, recover=True)
                with gateway.db() as connection:
                    interrupted = connection.execute("SELECT count(*) FROM publish_jobs WHERE status='review'").fetchone()[0]
                assert interrupted == len(fixture['jobs'])
                restored = workspaces.resolve(gateway.db, fixture['owner'], fixture['session_hash'])
                assert restored['id'] == (fixture['owner'] if label == 'v19_shape' else fixture['workspace'])
                result['post_migration_checks'] = {'legacy_interrupted_uploads_held_after_explicit_recovery': interrupted,
                                                   'legacy_session_scope_restored': True, 'real_provider_calls': 0}
            assert migration.fingerprint(source) == original
            results[label] = result
    assert migration.fingerprint(fixture['source']) == fixture['source_fingerprint']
    return results


def run_publishing_tests(url, output):
    import psycopg
    from psycopg import sql
    import database
    import test_publishing_v21

    original = test_publishing_v21.PublishingV21.setUp
    seen = []
    def postgres_fixture(instance):
        schema = 'publishing_' + uuid.uuid4().hex
        with psycopg.connect(url, autocommit=True) as admin:
            admin.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
        def discard():
            with psycopg.connect(url, autocommit=True) as admin:
                admin.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
        instance.addCleanup(discard)
        def connect(path=None):
            raw = psycopg.connect(url, options='-csearch_path=' + schema, connect_timeout=10)
            return database.Connection(raw, 'postgres')
        bridge = patch.object(database, 'connect', connect)
        bridge.start()
        instance.addCleanup(bridge.stop)
        original(instance)
        with instance.db() as connection:
            assert connection.dialect == 'postgres'
            assert connection.execute('SELECT current_schema()').fetchone()[0] == schema
        seen.append(instance.id())
    stream = io.StringIO()
    with patch.object(test_publishing_v21.PublishingV21, 'setUp', postgres_fixture):
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(test_publishing_v21.PublishingV21)
        result = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
    (output.parent / 'postgres-publishing-tests.txt').write_text(stream.getvalue())
    return {'suite': 'test_publishing_v21', 'database_connection': 'production PostgreSQL DB-API bridge',
            'isolated_schemas': len(seen), 'tests_run': result.testsRun, 'failures': len(result.failures),
            'errors': len(result.errors), 'skipped': len(result.skipped), 'successful': result.wasSuccessful(),
            'tests': seen, 'test_log': 'postgres-publishing-tests.txt'}


def run(output, pg_bin=None):
    import psycopg
    from cryptography.fernet import Fernet
    from scripts.check_postgres_v2 import binary_directory
    from scripts import migrate_to_postgres as migration

    output.parent.mkdir(parents=True, exist_ok=True)
    binaries = binary_directory(pg_bin)
    receipt = {'release': '2.1.0', 'database': 'PostgreSQL', 'transport': 'loopback TCP', 'unix_sockets': False,
               'validated_at': datetime.now(timezone.utc).isoformat(), 'live_provider_calls': 0,
               'scope': ['fresh concurrent initialization of all v2.1 tables',
                         'SQLite migrations with exact row/blob/status comparisons',
                         'publishing approval, lease and destination regressions against real PostgreSQL',
                         'resuming migrated provider checkpoints using controlled HTTP fixtures'],
               'not_validated': ['live provider acceptance or app approval', 'production deployment',
                                 'video rendering or encoding acceptance', 'old release binaries'],
               'successful': False}
    blocked = []
    def forbid_provider(*args, **kwargs):
        blocked.append('An unexpected real provider HTTP request was blocked')
        raise AssertionError('Real provider HTTP requests are forbidden in PostgreSQL validation')
    with tempfile.TemporaryDirectory(prefix='reels-v21-postgres-') as directory:
        temporary = Path(directory)
        data = temporary / 'database'
        init = subprocess.run([str(binaries / 'initdb'), '-D', str(data), '-A', 'trust', '-U', 'studio', '--encoding=UTF8'],
                              capture_output=True, text=True, timeout=45)
        if init.returncode:
            raise RuntimeError('PostgreSQL initialization failed: ' + init.stderr[-1200:])
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            port = listener.getsockname()[1]
        url = f'postgresql://studio@127.0.0.1:{port}/postgres'
        with (output.parent / 'postgres-server.log').open('w') as server_log:
            process = subprocess.Popen([str(binaries / 'postgres'), '-D', str(data), '-h', '127.0.0.1', '-p', str(port),
                                        '-c', 'unix_socket_directories='], stdout=server_log, stderr=server_log)
            try:
                for _ in range(100):
                    try:
                        with psycopg.connect(url, connect_timeout=1) as connection:
                            receipt['postgresql_version'] = connection.execute('SELECT version()').fetchone()[0]
                            receipt['server_version_num'] = connection.execute('SHOW server_version_num').fetchone()[0]
                            assert connection.execute('SHOW unix_socket_directories').fetchone()[0] == ''
                        break
                    except psycopg.OperationalError:
                        if process.poll() is not None:
                            raise RuntimeError('PostgreSQL exited during startup')
                        time.sleep(.1)
                else:
                    raise RuntimeError('PostgreSQL TCP startup timed out')
                print('Temporary PostgreSQL started; validating v2.1.', flush=True)
                environment = {'DATABASE_URL': url, 'STUDIO_STATE': str(temporary / 'application'),
                    'BILLING_MODE': 'sandbox', 'STORAGE_DRIVER': 'local', 'MAIL_MODE': 'file', 'STUDIO_ENV': 'development',
                    'ENABLE_LIVE_PUBLISH': '0', 'MAIL_WORKER': '0', 'PUBLISH_WORKER': '0', 'LOCAL_RENDER_WORKERS': '0',
                    'SOCIAL_TOKEN_KEY': Fernet.generate_key().decode(), 'META_API_VERSION': 'v27.0',
                    'LINKEDIN_API_VERSION': '202611', 'PUBLIC_ORIGIN': 'http://127.0.0.1:8000'}
                with patch.dict(os.environ, environment), patch('urllib.request.OpenerDirector.open', side_effect=forbid_provider):
                    import gateway
                    start = threading.Barrier(8)
                    def initialize(_):
                        start.wait()
                        gateway.init_all()
                    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                        list(pool.map(initialize, range(8)))
                    with gateway.db() as connection:
                        tables = [row[0] for row in connection.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public' ORDER BY table_name").fetchall()]
                        assert len(tables) == len(migration.TABLES) and set(tables) == migration.TABLE_SET
                        types = dict(connection.execute("SELECT column_name,data_type FROM information_schema.columns WHERE table_schema='public' AND table_name='publish_delivery'").fetchall())
                        assert types['checkpoint'] == 'bytea' and types['lease_until'] == 'double precision'
                        fresh_counts = {table: connection.execute('SELECT count(*) FROM ' + migration.quote_identifier(table)).fetchone()[0] for table in tables}
                    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                        list(pool.map(lambda _: gateway.init_all(), range(8)))
                    receipt['schema'] = {'fresh_concurrent_initializers': 8, 'repeat_initializers': 8,
                        'table_count': len(tables), 'tables': tables, 'fresh_row_counts': fresh_counts,
                        'migration_table_list_exact': True, 'checkpoint_type': types['checkpoint'], 'lease_until_type': types['lease_until']}
                    print('All 36 tables initialized concurrently; testing populated migrations.', flush=True)
                    receipt['migrations'] = migrate_fixtures(url, temporary, gateway)
                    print('Three SQLite migration fixtures passed; running PostgreSQL publishing regressions.', flush=True)
                    receipt['publishing_tests'] = run_publishing_tests(url, output)
                    receipt['blocked_provider_attempts'] = len(blocked)
                    assert not blocked
                    receipt['successful'] = receipt['publishing_tests']['successful']
                    if not receipt['successful']:
                        raise AssertionError('PostgreSQL publishing regressions failed; inspect postgres-publishing-tests.txt')
                    print('PostgreSQL v2.1 validation passed.', flush=True)
            except Exception as error:
                receipt['failure_type'] = type(error).__name__
                receipt['failure_summary'] = str(error)[:1000]
                raise
            finally:
                output.write_text(json.dumps(receipt, indent=2, sort_keys=True) + '\n')
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'validation' / 'postgres.json')
    parser.add_argument('--pg-bin', type=Path)
    args = parser.parse_args()
    run(args.output.resolve(), args.pg_bin)


if __name__ == '__main__':
    main()
