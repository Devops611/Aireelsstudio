#!/usr/bin/env python3
"""Exercise v2.0 workspaces and billing on a temporary PostgreSQL 16 server.

Requires psycopg[binary] and pgserver (or --pg-bin). Starts a disposable server on
loopback TCP, explicitly disables Unix sockets, and never contacts providers.
The workspace/billing test cases run against separate PostgreSQL schemas. Their
SQLite fixture connection is replaced with the real PostgreSQL DB-API bridge;
one dialect assertion is adapted to expect PostgreSQL. Application sources and
original tests remain unchanged.
"""
from __future__ import annotations

import argparse
import concurrent.futures
from contextlib import closing
import hashlib
from datetime import datetime, timezone
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import sqlite3
import threading
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def binary_directory(explicit=None):
    if explicit:
        result = Path(explicit).resolve()
    else:
        spec = importlib.util.find_spec('pgserver')
        if spec is None or not spec.submodule_search_locations:
            raise RuntimeError('Install pgserver or provide --pg-bin with PostgreSQL 16 binaries')
        result = Path(next(iter(spec.submodule_search_locations))) / 'pginstall' / 'bin'
    if not all((result / name).is_file() for name in ('initdb', 'postgres')):
        raise RuntimeError('PostgreSQL initdb/postgres binaries are missing')
    return result



def check_mail_claim_precision(db, root):
    """Subsecond schedules and lease boundaries must survive PostgreSQL storage."""
    import mailer
    moment = 1797264000.125
    with patch.object(mailer.time, 'time', return_value=moment):
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            mid = mailer.enqueue(c, root, 'local@example.test', 'Local precision fixture', 'No delivery is attempted.')
    with db() as c:
        row = c.execute('SELECT due,created,updated FROM mail_outbox WHERE id=?', (mid,)).fetchone()
        assert row == (moment, moment, moment), 'Epoch precision was lost in PostgreSQL storage'
    with patch.object(mailer.time, 'time', return_value=moment - .001):
        assert mailer._claim(db) is None, 'Mail became eligible before its due time'
    with patch.object(mailer.time, 'time', return_value=moment):
        first = mailer._claim(db)
        assert first and first['id'] == mid
        assert mailer._claim(db) is None, 'Mail was claimed twice under a current lease'
    with patch.object(mailer.time, 'time', return_value=moment + mailer.LEASE_SECONDS - .001):
        assert mailer._claim(db) is None, 'Mail lease expired before its precise boundary'
    with patch.object(mailer.time, 'time', return_value=moment + mailer.LEASE_SECONDS):
        second = mailer._claim(db)
        assert second and second['lease'] != first['lease'] and second['attempts'] == 2
        assert not mailer._finish(db, first, True), 'Old mail worker escaped lease fencing'
        assert mailer._finish(db, second, True)
    return {'exact_epoch_float_roundtrip': True, 'due_boundary': True,
            'lease_boundary': True, 'stale_worker_fenced': True, 'messages_delivered': 0}


def check_migrations(url, temporary, gateway):
    """Compare every migrated row, including sealed payloads and float epochs."""
    import psycopg
    from psycopg import sql
    import account_security
    import audit
    import billing
    import database
    import readiness
    import render_queue
    import workspaces

    spec = importlib.util.spec_from_file_location('studio_migration_v2_check', ROOT / 'scripts/migrate_to_postgres.py')
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    legacy_tables = (
        'users', 'sessions', 'social_states', 'social_connections', 'publish_jobs',
        'metric_snapshots', 'agent_tasks', 'campaigns', 'campaign_tasks', 'brands',
        'billing_accounts', 'credit_ledger', 'credit_reservations', 'billing_events',
        'billing_invoices', 'billing_subscriptions', 'billing_checkouts',
        'render_jobs', 'render_workers', 'asset_archives',
    )
    def snapshot(factory, tables):
        def encode(value):
            return {'bytes_hex': bytes(value).hex()} if isinstance(value, (bytes, memoryview)) else value
        with factory() as c:
            return {table: sorted(json.dumps([encode(v) for v in row], ensure_ascii=False, sort_keys=True)
                                  for row in c.execute('SELECT * FROM ' + migration.quote_identifier(table)).fetchall())
                    for table in tables}

    with patch.dict(os.environ, {'DATABASE_URL': ''}):
        gateway.init_all()
        owner = gateway.register('owner@migration.test', 'Migration-fixture-password')
        member = gateway.register('member@migration.test', 'Migration-fixture-password')
        raw_session = gateway.session(owner)
        session_hash = hashlib.sha256(raw_session.encode()).hexdigest()
        team = workspaces.create(gateway.db, owner, 'Migration team')
        invitation = workspaces.invite(gateway.db, owner, team['id'], 'member@migration.test', 'editor')
        with gateway.db() as c:
            c.execute('UPDATE account_security SET email_verified=1,verified_at=? WHERE uid=?', (int(time.time()), member))
        workspaces.accept(gateway.db, member, invitation['token'], True)
        workspaces.invite(gateway.db, owner, team['id'], 'pending@migration.test', 'viewer')
        workspaces.switch(gateway.db, owner, session_hash, team['id'])
        account_security.request_verification(gateway.db, owner, gateway.STATE)
        with gateway.db() as c:
            c.execute('BEGIN IMMEDIATE')
            render_queue.enqueue(c, team['id'], {'id': uuid.uuid4().hex, 'title': 'Migration queue fixture',
                                                'scenes': ['One scene'], 'storyboard': [], 'style': 'cinematic'})
            c.execute('INSERT INTO social_connections VALUES(?,?,?,?)',
                      (team['id'], 'youtube', b'\x00\xffopaque-encrypted-fixture', int(time.time())))
        audit.record(gateway.db, owner, team['id'], 'workspace.created', team['id'])
        readiness.run(gateway.db, gateway.STATE, owner, 'database')
        source = gateway.DB
        before = snapshot(gateway.db, migration.TABLES)
        account_before = billing.account(gateway.db, owner)
        # Build a v1.9-shaped SQLite fixture with genuine personal-account IDs.
        legacy = temporary / 'legacy-v19.sqlite'
        with closing(sqlite3.connect(source)) as current, closing(sqlite3.connect(legacy)) as old:
            current.backup(old)
        with closing(sqlite3.connect(legacy)) as old, old:
            old.execute('PRAGMA foreign_keys=OFF')
            for table in reversed(migration.TABLES):
                if table not in legacy_tables:
                    old.execute('DROP TABLE ' + migration.quote_identifier(table))
            for table in ('render_jobs', 'social_connections'):
                old.execute('UPDATE ' + table + ' SET uid=? WHERE uid=?', (owner, team['id']))
        old_snapshot = snapshot(lambda: database.connect(legacy), legacy_tables)
        original = migration.fingerprint(source)

    result = {}
    for label, sqlite_path, rows, expected_tables in (
            ('v2', source, before, migration.TABLES),
            ('v1_9', legacy, old_snapshot, legacy_tables)):
        name = 'migration_' + label
        with psycopg.connect(url, autocommit=True) as admin:
            admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
        target_url = url.rsplit('/', 1)[0] + '/' + name
        with patch.dict(os.environ, {'DATABASE_URL': target_url}):
            dry = migration.migrate(sqlite_path)
            assert not dry['applied'] and dry['source_files_unchanged']
            applied = migration.migrate(sqlite_path, apply=True)
            after = snapshot(gateway.db, expected_tables)
            assert after == rows, 'Migration altered one or more ' + label + ' field values'
            try:
                migration.migrate(sqlite_path, apply=True)
                raise AssertionError('A populated migration destination was accepted')
            except migration.MigrationError:
                pass
            assert snapshot(gateway.db, expected_tables) == rows
            assert applied['source_files_unchanged'] and not applied['statuses_changed']
            if label == 'v1_9':
                restored = workspaces.resolve(gateway.db, owner, session_hash)
                assert restored['id'] == owner and restored['kind'] == 'personal'
                assert len(render_queue.list_jobs(gateway.db, owner)) == 1
                assert render_queue.list_jobs(gateway.db, owner)[0]['status'] == 'queued'
            else:
                restored = workspaces.resolve(gateway.db, owner, session_hash)
                assert restored['id'] == team['id']
                assert workspaces.require(gateway.db, member, team['id'])['role'] == 'editor'
            account_after = billing.account(gateway.db, owner)
            assert all(account_after[key] == account_before[key] for key in ('balance', 'reserved', 'available', 'used'))
            result[label] = {
                'dry_run': True, 'apply': True, 'all_rows_exact': True,
                'source_files_unchanged': True, 'repeat_apply_rejected': True,
                'credit_totals_preserved': True, 'session_scope_preserved': True,
                'row_counts': applied['copied_rows'], 'copied_total': applied['copied_total'],
            }
    assert migration.fingerprint(source) == original, 'Original v2 SQLite source was changed'
    return result


def run(output, binaries=None):
    import psycopg
    from psycopg import sql
    import database
    import workspaces
    import test_workspaces
    import test_workspace_billing

    output.mkdir(parents=True, exist_ok=True)
    binaries = binary_directory(binaries)
    receipt = {
        'release': '2.0.0', 'database': 'PostgreSQL', 'transport': 'loopback TCP',
        'unix_sockets': False, 'live_provider_calls': False,
        'validated_at': datetime.now(timezone.utc).isoformat(),
    }
    with tempfile.TemporaryDirectory(prefix='reels-v2-pg-check-') as temporary:
        temp = Path(temporary)
        data = temp / 'postgres'
        initialized = subprocess.run(
            [str(binaries / 'initdb'), '-D', str(data), '-A', 'trust', '-U', 'studio', '--encoding=UTF8'],
            capture_output=True, text=True, timeout=45,
        )
        if initialized.returncode:
            raise RuntimeError('PostgreSQL initialization failed: ' + initialized.stderr[-2000:])
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        url = f'postgresql://studio@127.0.0.1:{port}/postgres'
        with (output / 'postgres-server.log').open('w') as server_log:
            process = subprocess.Popen(
                [str(binaries / 'postgres'), '-D', str(data), '-h', '127.0.0.1', '-p', str(port),
                 '-c', 'unix_socket_directories='], stdout=server_log, stderr=server_log,
            )
            try:
                for attempt in range(100):
                    try:
                        with psycopg.connect(url, connect_timeout=1) as c:
                            version = c.execute('SELECT version()').fetchone()[0]
                            number = c.execute('SHOW server_version_num').fetchone()[0]
                        break
                    except psycopg.OperationalError:
                        if process.poll() is not None:
                            raise RuntimeError('PostgreSQL exited during startup; inspect postgres-server.log')
                        time.sleep(.1)
                else:
                    raise RuntimeError('PostgreSQL TCP startup timed out')
                if not 160000 <= int(number) < 170000:
                    raise RuntimeError('This release check expects PostgreSQL 16')
                receipt['postgresql_version'] = version
                print('PostgreSQL 16 started on loopback TCP.', flush=True)

                env = {
                    'DATABASE_URL': url, 'STUDIO_STATE': str(temp / 'studio'),
                    'BILLING_MODE': 'sandbox', 'STORAGE_DRIVER': 'local', 'MAIL_MODE': 'file',
                    'STUDIO_ENV': 'development', 'ENABLE_LIVE_PUBLISH': '0',
                    'MAIL_WORKER': '0', 'PUBLISH_WORKER': '0', 'LOCAL_RENDER_WORKERS': '0',
                    'PUBLIC_ORIGIN': 'http://127.0.0.1:8000',
                }
                with patch.dict(os.environ, env):
                    import gateway
                    # Exercise synchronized first startup before any table exists.
                    start = threading.Barrier(8)
                    def initialize(_):
                        start.wait()
                        gateway.init_all()
                    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                        list(pool.map(initialize, range(8)))
                    receipt['concurrent_fresh_init_all'] = True
                    gateway.init_all()
                    with gateway.db() as c:
                        tables = [r[0] for r in c.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public' ORDER BY table_name").fetchall()]
                        expected = {
                            'users', 'sessions', 'account_security', 'account_tokens', 'auth_rate_limits',
                            'mail_outbox', 'studio_workspaces', 'workspace_members', 'workspace_sessions',
                            'workspace_invites', 'billing_workspaces', 'audit_events', 'verification_runs',
                        }
                        if not expected.issubset(tables):
                            raise AssertionError('Missing v2.0 tables: ' + ', '.join(sorted(expected - set(tables))))
                        cascade = c.execute("""SELECT rc.delete_rule FROM information_schema.referential_constraints rc
                            JOIN information_schema.table_constraints tc ON tc.constraint_name=rc.constraint_name
                            AND tc.constraint_schema=rc.constraint_schema
                            WHERE tc.table_schema='public' AND tc.table_name='workspace_sessions'""").fetchall()
                        if len(cascade) != 2 or any(row[0] != 'CASCADE' for row in cascade):
                            raise AssertionError('Workspace session foreign keys must delete with sessions/workspaces')
                    receipt['schema_tables'] = tables
                    receipt['gateway_init_all'] = True
                    receipt['workspace_session_foreign_keys'] = 'ON DELETE CASCADE'
                    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                        list(pool.map(lambda _: gateway.init_all(), range(8)))
                    receipt['concurrent_idempotent_init_all'] = True
                    receipt['mail_claims'] = check_mail_claim_precision(gateway.db, gateway.STATE)
                    receipt['migrations'] = check_migrations(url, temp, gateway)

                    # Exercise the unchanged tests against real PostgreSQL. Each
                    # test gets a separate schema; every query goes through the
                    # production database.Connection qmark translation bridge.
                    original_fixture = test_workspaces.WorkspaceFixture.setUp
                    def pg_fixture(instance):
                        schema = 'test_' + uuid.uuid4().hex
                        with psycopg.connect(url, autocommit=True) as c:
                            c.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
                        def discard():
                            with psycopg.connect(url, autocommit=True) as c:
                                c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
                        instance.addCleanup(discard)
                        def pg_connection(path=None):
                            raw = psycopg.connect(url, options='-csearch_path=' + schema, connect_timeout=10)
                            return database.Connection(raw, 'postgres')
                        connection_patch = patch.object(database, 'connect', pg_connection)
                        connection_patch.start()
                        instance.addCleanup(connection_patch.stop)
                        original_fixture(instance)
                    def postgres_direct_connection_test(instance):
                        instance.join('editor')
                        factory = workspaces.scoped_db(instance.db, instance.users['editor'], instance.wid, 'content.write')
                        connection = factory()
                        try:
                            connection.execute('INSERT INTO scoped_mutations VALUES(?,?)', ('first', instance.wid))
                            connection.commit()
                            connection.execute('INSERT INTO scoped_mutations VALUES(?,?)', ('rolled-back', instance.wid))
                            connection.rollback()
                            connection.executescript('BEGIN IMMEDIATE; SELECT 1')
                            instance.assertEqual(connection.dialect, 'postgres')
                            connection.commit()
                            workspaces.update_member(instance.db, instance.owner, instance.wid, instance.users['editor'])
                            with instance.assertRaises(PermissionError):
                                connection.execute('INSERT INTO scoped_mutations VALUES(?,?)', ('forbidden', instance.wid))
                            instance.assertTrue(connection.closed)
                        finally:
                            connection.close()
                        with instance.db() as check:
                            instance.assertEqual(check.execute('SELECT id FROM scoped_mutations').fetchall(), [('first',)])
                    stream = io.StringIO()
                    with patch.object(test_workspaces.WorkspaceFixture, 'setUp', pg_fixture), patch.object(
                            test_workspaces.WorkspaceTests, 'test_scoped_factory_commit_rollback_and_direct_execute',
                            postgres_direct_connection_test):
                        suite = unittest.TestSuite([
                            unittest.defaultTestLoader.loadTestsFromTestCase(test_workspaces.WorkspaceTests),
                            unittest.defaultTestLoader.loadTestsFromTestCase(test_workspace_billing.WorkspaceBillingTests),
                        ])
                        result = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
                    (output / 'postgres-tests.txt').write_text(stream.getvalue())
                    receipt.update(tests_run=result.testsRun, failures=len(result.failures), errors=len(result.errors),
                                   skipped=len(result.skipped), test_suites=['test_workspaces', 'test_workspace_billing'],
                                   dialect_assertion_adapted_to_postgres=True, successful=result.wasSuccessful())
                    (output / 'postgresql-v2-validation.json').write_text(json.dumps(receipt, indent=2) + '\n')
                    print(stream.getvalue(), flush=True)
                    if not result.wasSuccessful():
                        raise AssertionError('PostgreSQL tests failed; inspect postgres-tests.txt')
                    print('PostgreSQL v2.0 validation passed.', flush=True)
                    return receipt
            finally:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'validation-v2' / 'postgres')
    parser.add_argument('--pg-bin', type=Path)
    args = parser.parse_args()
    run(args.output.resolve(), args.pg_bin)


if __name__ == '__main__':
    main()
