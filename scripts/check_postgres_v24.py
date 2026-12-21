#!/usr/bin/env python3
"""Rehearse model persistence, bridge leases and v2.3 upgrades on disposable DBs.

Requires an actual v2.3 source tree for the legacy fixture. Full mode also needs
psycopg[binary] and pgserver (or --pg-bin). PostgreSQL listens only on loopback;
no existing DSN is used. Provider responses are explicit local fixtures. This
does not verify cloud inference, GPU hardware, model downloads or deployment.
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
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MODEL_TABLES = {'model_connections', 'model_routes', 'model_bridge_jobs'}

LEGACY_PROGRAM = r'''
import hashlib,json,time
import gateway,workspaces,account_security,social,projects
assert gateway.VERSION == '2.3.0'
gateway.init_all()
owner=gateway.register('owner@model-migration.test','Fixture-password-unchanged')
member=gateway.register('editor@model-migration.test','Fixture-password-unchanged')
session_hash=hashlib.sha256(gateway.session(owner).encode()).hexdigest()
wid=workspaces.create(gateway.db,owner,'Legacy v2.3 model upgrade fixture')['id']
invite=workspaces.invite(gateway.db,owner,wid,'editor@model-migration.test','editor')
with gateway.db() as c:
    c.execute('UPDATE account_security SET email_verified=1,verified_at=? WHERE uid=?',(int(time.time()),member))
workspaces.accept(gateway.db,member,invite['token'],True)
workspaces.switch(gateway.db,owner,session_hash,wid)
account_security.request_verification(gateway.db,owner,gateway.STATE)
with gateway.db() as c:
    c.execute('INSERT INTO social_connections VALUES(?,?,?,?)',(wid,'youtube',social.vault().encrypt(json.dumps({'access_token':'fixture-social-token'}).encode()),int(time.time())))
job=projects.submit(gateway.db,gateway.STATE,wid,{'script':'Keep all of this original narration.','target_seconds':17,'pacing_mode':'natural'},'v23-model-upgrade')
with gateway.db() as c:
    tables=[r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
assert len(tables)==36
print(json.dumps({'source_version':gateway.VERSION,'owner':owner,'workspace':wid,'session_hash':session_hash,'project':job['id'],'tables':tables}))
'''

BRIDGE_PROCESS = r'''
import json,sys,time
import database,model_connections as m,model_providers
def forbidden(*args,**kwargs):
    raise AssertionError('A real provider call is forbidden in this PostgreSQL service rehearsal')
model_providers.request_json=forbidden
value=json.loads(sys.stdin.read())
token=value['token']; worker=value['worker']; db=database.connect
until=time.monotonic()+6
job=None
while time.monotonic()<until:
    job=m.bridge_poll(db,token,worker,root=value['root'])['job']
    if job:break
    time.sleep(.03)
assert job is not None
again=m.bridge_poll(db,token,worker,root=value['root'])['job']
assert (again['id'],again['lease_token'])==(job['id'],job['lease_token'])
m.bridge_heartbeat(db,token,{**worker,'job_id':job['id'],'lease_token':job['lease_token']},root=value['root'])
body={'worker_id':worker['worker_id'],'job_id':job['id'],'lease_token':job['lease_token'],'result':{'text':'Cross-process inference fixture.','model':worker['model']}}
assert m.bridge_complete(db,token,body,root=value['root'])=={'ok':True}
assert m.bridge_complete(db,token,body,root=value['root'])=={'ok':True}
print(json.dumps({'claimed':True,'same_lease_poll_recovery':True,'heartbeat':True,'idempotent_completion':True,'local_provider_calls':0}))
'''


def sqlite_factory(path):
    import database
    # These fixtures have no running process and are checkpointed on last close.
    # Immutable reads avoid creating fresh WAL/SHM sidecars just for inspection.
    return lambda: database.Connection(sqlite3.connect(Path(path).as_uri() + '?mode=ro&immutable=1', uri=True), 'sqlite')


def snapshot(factory, tables):
    from scripts import migrate_to_postgres as migration
    def encode(value):
        return {'bytes_hex': bytes(value).hex()} if isinstance(value, (bytes, memoryview)) else value
    with factory() as c:
        return {table: sorted(json.dumps([encode(value) for value in row], ensure_ascii=False, sort_keys=True)
                              for row in c.execute('SELECT * FROM ' + migration.quote_identifier(table)).fetchall())
                for table in tables}


def legacy_and_sqlite_upgrade(temporary, legacy_source):
    import gateway
    import model_connections as models
    from scripts import migrate_to_postgres as migration

    legacy_source = Path(legacy_source).resolve()
    if not (legacy_source / 'gateway.py').is_file():
        raise RuntimeError('An actual v2.3 source tree is required; pass --legacy-source PATH')
    state = temporary / 'v23-source-state'
    state.mkdir()
    environment = dict(os.environ, DATABASE_URL='', STUDIO_STATE=str(state))
    source = subprocess.run([sys.executable, '-c', LEGACY_PROGRAM], cwd=legacy_source,
                            env=environment, capture_output=True, text=True, timeout=30)
    if source.returncode:
        raise RuntimeError('The actual v2.3 fixture process failed; its database was not treated as validated.')
    identity = json.loads(source.stdout)
    original = state / 'accounts.sqlite'
    original_fingerprint = migration.fingerprint(original)
    old_tables = identity['tables']
    before = snapshot(sqlite_factory(original), old_tables)
    upgraded_state = temporary / 'upgraded-sqlite-state'
    upgraded_state.mkdir()
    upgraded = upgraded_state / 'accounts.sqlite'
    with closing(sqlite3.connect(original.as_uri() + '?mode=ro&immutable=1', uri=True)) as old, \
         closing(sqlite3.connect(upgraded)) as new:
        old.backup(new)
    with patch.dict(os.environ, {'DATABASE_URL': '', 'STUDIO_STATE': str(upgraded_state)}), \
         patch.object(gateway, 'STATE', upgraded_state), patch.object(gateway, 'DB', upgraded):
        gateway.init_all()
        gateway.init_all()
        assert snapshot(gateway.db, old_tables) == before, 'Additive initialization altered old data'
        with gateway.db() as c:
            tables = {row[0] for row in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            assert tables == migration.TABLE_SET and len(tables) == len(migration.TABLES)
            assert c.execute('PRAGMA foreign_key_check').fetchall() == []
        connection = models.save_connection(gateway.db, identity['owner'], identity['workspace'],
            {'name': 'Migrated workspace model', 'transport': 'direct', 'adapter': 'openai',
             'base_url': 'https://fixture.example.test/v1', 'model': 'fixture-model',
             'api_key': 'private-model-migration-fixture'},
            session_hash=identity['session_hash'], root=upgraded_state)
        selected = models.set_route(gateway.db, identity['owner'], identity['workspace'],
            {'connection_id': connection['id'], 'connection_revision': connection['revision'], 'expected_revision': 0},
            session_hash=identity['session_hash'])
        generate, _, check = models.bind(gateway.db, identity['owner'], identity['workspace'],
            {'model_route_revision': selected['revision'], 'model_connection_revision': connection['revision']},
            session_hash=identity['session_hash'], root=upgraded_state)
        with patch('model_providers.request_json', return_value={'choices': [
                {'message': {'content': 'Complete migrated model response.'}, 'finish_reason': 'stop'}]}):
            assert generate([{'role': 'user', 'content': 'Migration fixture only.'}]) == 'Complete migrated model response.'
        check()
        with gateway.db() as c:
            blob = bytes(c.execute('SELECT secret FROM model_connections WHERE id=?', (connection['id'],)).fetchone()[0])
            assert b'private-model-migration-fixture' not in blob and blob
        assert snapshot(gateway.db, old_tables) == before, 'Model configuration altered legacy rows'
        current_rows = snapshot(gateway.db, migration.TABLES)
    assert migration.fingerprint(original) == original_fingerprint
    receipt = {'source_release': identity['source_version'], 'source_is_actual_release_process': True,
               'source_table_count': 36, 'upgraded_table_count': 39,
               'all_legacy_rows_and_blobs_exact': True, 'foreign_keys_valid': True,
               'existing_workspace_session_authorized_model_configuration': True,
               'saved_credential_encrypted': True, 'local_fixture_generation_after_upgrade': True,
               'source_files_unchanged': True, 'real_provider_calls': 0}
    fixtures = {
        'v23': {'path': original, 'tables': old_tables, 'rows': before, 'identity': identity},
        'v24': {'path': upgraded, 'tables': migration.TABLES, 'rows': current_rows, 'identity': identity},
    }
    return receipt, fixtures


def postgres_migrations(url, fixtures):
    import psycopg
    from psycopg import sql
    import database
    import model_connections as models
    import social
    from scripts import migrate_to_postgres as migration

    receipts = {}
    for label, fixture in fixtures.items():
        target_name = 'models_migration_' + label
        with psycopg.connect(url, autocommit=True) as admin:
            admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(target_name)))
        target_url = url.rsplit('/', 1)[0] + '/' + target_name
        before = migration.fingerprint(fixture['path'])
        with patch.dict(os.environ, {'DATABASE_URL': target_url}):
            dry = migration.migrate(fixture['path'])
            assert not dry['applied'] and len(dry['target_tables_to_create']) == len(migration.TABLES)
            with database.connect() as c:
                assert c.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema='public'").fetchone()[0] == 0
            applied = migration.migrate(fixture['path'], apply=True)
            assert applied['applied'] and applied['source_files_unchanged'] and not applied['statuses_changed']
            assert set(applied['copied_rows']) == migration.TABLE_SET
            assert snapshot(database.connect, fixture['tables']) == fixture['rows']
            with database.connect() as c:
                table_count = c.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema='public'").fetchone()[0]
                assert table_count == len(migration.TABLES)
                token = c.execute('SELECT token FROM social_connections WHERE uid=?', (fixture['identity']['workspace'],)).fetchone()[0]
                assert social._decode(token)['access_token'] == 'fixture-social-token'
                if label == 'v23':
                    assert all(c.execute('SELECT count(*) FROM ' + table).fetchone()[0] == 0 for table in MODEL_TABLES)
            identity = fixture['identity']
            if label == 'v24':
                selected = models.route(database.connect, identity['owner'], identity['workspace'], session_hash=identity['session_hash'])
                callback, _, _ = models.bind(database.connect, identity['owner'], identity['workspace'],
                    {'model_route_revision': selected['revision'], 'model_connection_revision': selected['connection_revision']},
                    session_hash=identity['session_hash'])
                with patch('model_providers.request_json', return_value={'choices': [
                        {'message': {'content': 'Decrypted migrated model.'}, 'finish_reason': 'stop'}]}):
                    assert callback([{'role': 'user', 'content': 'Model migration fixture.'}]) == 'Decrypted migrated model.'
            try:
                migration.migrate(fixture['path'], apply=True)
            except migration.MigrationError:
                pass
            else:
                raise AssertionError('A populated migration destination was accepted')
            assert migration.fingerprint(fixture['path']) == before
            receipts[label] = {'source_table_count': len(fixture['tables']), 'destination_table_count': 39,
                'dry_run_no_destination_tables': True, 'apply': True, 'all_source_rows_and_blobs_exact': True,
                'statuses_unchanged': True, 'source_files_unchanged': True, 'repeat_apply_rejected': True,
                'original_oauth_key_decrypted_token': True, 'model_key_decrypted_credential': label == 'v24',
                'copied_rows': applied['copied_rows'], 'copied_total': applied['copied_total']}
    return receipts


def postgres_service_tests(url, output):
    import psycopg
    from psycopg import sql
    import database
    import test_model_connections as registry
    import test_model_bridge_queue as bridge

    original = registry.ModelFixture.setUp
    names = []
    def fixture(instance):
        schema = 'models_' + uuid.uuid4().hex
        with psycopg.connect(url, autocommit=True) as admin:
            admin.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
        def discard():
            with psycopg.connect(url, autocommit=True) as admin:
                admin.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
        instance.addCleanup(discard)
        def connect(path=None):
            return database.Connection(psycopg.connect(url, options='-csearch_path=' + schema, connect_timeout=10), 'postgres')
        override = patch.object(database, 'connect', connect)
        override.start()
        instance.addCleanup(override.stop)
        original(instance)
        with instance.db() as c:
            assert c.dialect == 'postgres' and c.execute('SELECT current_schema()').fetchone()[0] == schema
        names.append(instance.id())
    stream = io.StringIO()
    with patch.object(registry.ModelFixture, 'setUp', fixture):
        suite = unittest.TestSuite([
            unittest.defaultTestLoader.loadTestsFromTestCase(registry.ModelConnectionTests),
            unittest.defaultTestLoader.loadTestsFromTestCase(bridge.ModelBridgeQueueTests),
        ])
        result = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
    log = output.with_name(output.stem + '-tests.txt')
    log.write_text(stream.getvalue())
    return {'tests_run': result.testsRun, 'failures': len(result.failures), 'errors': len(result.errors),
            'skipped': len(result.skipped), 'successful': result.wasSuccessful(),
            'isolated_postgresql_schemas': len(names), 'test_log': log.name, 'tests': names}


def cross_process_bridge(temporary):
    import gateway
    import model_connections as models
    import workspaces

    owner = gateway.register('postgres-bridge@fixture.test', 'Only-a-local-fixture-password')
    session_hash = hashlib.sha256(gateway.session(owner).encode()).hexdigest()
    workspace = workspaces.resolve(gateway.db, owner, session_hash)['id']
    created = models.save_connection(gateway.db, owner, workspace,
        {'name': 'PostgreSQL bridge', 'transport': 'bridge', 'adapter': 'openai',
         'model': 'local-fixture', 'timeout_seconds': 10}, session_hash=session_hash, root=temporary)
    issued = models.action(gateway.db, owner, workspace,
        {'id': created['id'], 'expected_revision': created['revision'], 'action': 'bridge_token'},
        session_hash=session_hash, root=temporary)
    connection = issued['connection']
    selected = models.set_route(gateway.db, owner, workspace,
        {'connection_id': connection['id'], 'connection_revision': connection['revision'], 'expected_revision': 0},
        session_hash=session_hash)
    worker = {'worker_id': 'separate-api-process', 'model': 'local-fixture', 'adapter': 'openai', 'device': 'Service fixture, no GPU'}
    models.bridge_heartbeat(gateway.db, issued['worker_token'], worker, root=temporary)
    generate, _, _ = models.bind(gateway.db, owner, workspace,
        {'model_route_revision': selected['revision'], 'model_connection_revision': connection['revision']},
        session_hash=session_hash, root=temporary)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(generate, [{'role': 'user', 'content': 'Separate PostgreSQL process fixture.'}])
        try:
            response = subprocess.run([sys.executable, '-c', BRIDGE_PROCESS], cwd=ROOT,
                input=json.dumps({'token': issued['worker_token'], 'worker': worker, 'root': str(temporary)}),
                capture_output=True, text=True, timeout=15)
            if response.returncode:
                raise RuntimeError('Separate-process bridge service rehearsal failed')
            assert future.result(timeout=4) == 'Cross-process inference fixture.'
            worker_result = json.loads(response.stdout)
        finally:
            with gateway.db() as c:
                c.execute("UPDATE model_bridge_jobs SET deadline=0 WHERE status IN ('queued','running')")
    with gateway.db() as c:
        row = c.execute('SELECT status,request,result,completion_hash FROM model_bridge_jobs WHERE connection_id=?',
                        (connection['id'],)).fetchone()
        assert row[0] == 'completed' and not row[1] and not row[2] and row[3]
    return {'separate_os_process': True, 'shared_database': 'PostgreSQL',
            'role': 'separate gateway bridge-handler process, not a GPU runtime',
            'queued_request_encrypted': True, 'result_consumed_and_purged': True,
            'real_model_inference': False, **worker_result}


def run(output, legacy_source, pg_bin=None, sqlite_only=False):
    from cryptography.fernet import Fernet
    from scripts.check_postgres_v2 import binary_directory
    from scripts import migrate_to_postgres as migration

    output = Path(output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    receipt = {'release': '2.4.0', 'validated_at': datetime.now(timezone.utc).isoformat(),
               'successful': False, 'real_provider_calls': 0, 'messages_sent': 0,
               'not_validated': ['live cloud inference', 'GPU hardware or model fit', 'production deployment', 'video encoding']}
    with tempfile.TemporaryDirectory(prefix='reels-v24-database-') as folder:
        temporary = Path(folder)
        environment = {'DATABASE_URL': '', 'STUDIO_STATE': str(temporary / 'application'),
            'STUDIO_ENV': 'development', 'BILLING_MODE': 'sandbox', 'STORAGE_DRIVER': 'local',
            'MAIL_MODE': 'file', 'MAIL_WORKER': '0', 'PUBLISH_WORKER': '0', 'LOCAL_RENDER_WORKERS': '0',
            'ENABLE_LIVE_PUBLISH': '0', 'PUBLIC_ORIGIN': 'http://127.0.0.1:8000',
            'STUDIO_SECRET_KEY': Fernet.generate_key().decode(), 'SOCIAL_TOKEN_KEY': Fernet.generate_key().decode(),
            'MODEL_CONNECTION_KEY': Fernet.generate_key().decode(), 'MODEL_ALLOWED_ORIGINS': '',
            'META_API_VERSION': 'v27.0', 'LINKEDIN_API_VERSION': '202611'}
        with patch.dict(os.environ, environment):
            try:
                receipt['sqlite_upgrade'], fixtures = legacy_and_sqlite_upgrade(temporary, legacy_source)
                print('Actual v2.3 SQLite source upgraded additively to39 tables; old rows unchanged.', flush=True)
                if sqlite_only:
                    receipt['postgresql'] = {'executed': False, 'reason': 'SQLite-only run requested'}
                    receipt['successful'] = True
                    return receipt
                import psycopg
                binaries = binary_directory(pg_bin)
                data = temporary / 'postgres-data'
                initialized = subprocess.run([str(binaries / 'initdb'), '-D', str(data), '-A', 'trust',
                    '-U', 'studio', '--encoding=UTF8'], capture_output=True, text=True, timeout=45)
                if initialized.returncode:
                    raise RuntimeError('Disposable PostgreSQL initialization failed')
                with socket.socket() as listener:
                    listener.bind(('127.0.0.1', 0))
                    port = listener.getsockname()[1]
                url = f'postgresql://studio@127.0.0.1:{port}/postgres'
                log_path = output.with_name(output.stem + '-server.log')
                with log_path.open('w') as log:
                    server = subprocess.Popen([str(binaries / 'postgres'), '-D', str(data), '-h', '127.0.0.1',
                        '-p', str(port), '-c', 'unix_socket_directories='], stdout=log, stderr=log)
                    try:
                        for _ in range(100):
                            try:
                                with psycopg.connect(url, connect_timeout=1) as c:
                                    version = c.execute('SELECT version()').fetchone()[0]
                                    assert c.execute('SHOW unix_socket_directories').fetchone()[0] == ''
                                break
                            except psycopg.OperationalError:
                                if server.poll() is not None:
                                    raise RuntimeError('Disposable PostgreSQL exited during startup')
                                time.sleep(.1)
                        else:
                            raise RuntimeError('Disposable PostgreSQL startup timed out')
                        with patch.dict(os.environ, {'DATABASE_URL': url}):
                            import gateway
                            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                                list(pool.map(lambda _: gateway.init_all(), range(8)))
                            with gateway.db() as c:
                                tables = {r[0] for r in c.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public'")}
                                assert tables == migration.TABLE_SET and len(tables) == len(migration.TABLES)
                                types = dict(c.execute("SELECT column_name,data_type FROM information_schema.columns WHERE table_schema='public' AND table_name='model_bridge_jobs'").fetchall())
                                assert types['request'] == types['result'] == 'bytea'
                                assert types['deadline'] == types['lease_until'] == 'double precision'
                            receipt['postgresql'] = {'executed': True, 'version': version, 'loopback_tcp_only': True,
                                'unix_sockets': False, 'table_count': 39, 'concurrent_initializations': 8,
                                'encrypted_payload_type': 'bytea', 'deadline_type': 'double precision', 'server_log': log_path.name}
                            print('Temporary PostgreSQL initialized all39 tables; checking migrations.', flush=True)
                            receipt['migrations'] = postgres_migrations(url, fixtures)
                            print('Both populated SQLite migrations preserved all rows and encrypted bytes.', flush=True)
                            receipt['model_service_tests'] = postgres_service_tests(url, output)
                            if not receipt['model_service_tests']['successful']:
                                raise RuntimeError('PostgreSQL model service tests failed; see the test log')
                            receipt['cross_process_bridge'] = cross_process_bridge(temporary)
                            receipt['successful'] = True
                            print('PostgreSQL model tests and separate-process bridge service passed.', flush=True)
                    finally:
                        server.terminate()
                        try:
                            server.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            server.kill()
                            server.wait(timeout=5)
            except Exception as error:
                receipt['failure_type'] = type(error).__name__
                receipt['failure_summary'] = str(error)[:400]
                raise
            finally:
                output.write_text(json.dumps(receipt, indent=2, sort_keys=True) + '\n')
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'validation' / 'models-postgres.json')
    parser.add_argument('--legacy-source', type=Path, default=ROOT.parent / 'v2.3')
    parser.add_argument('--pg-bin', type=Path)
    parser.add_argument('--sqlite-only', action='store_true')
    options = parser.parse_args()
    run(options.output, options.legacy_source, options.pg_bin, options.sqlite_only)


if __name__ == '__main__':
    main()
