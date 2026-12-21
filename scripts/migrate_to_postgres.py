#!/usr/bin/env python3
"""Copy a stopped AI Reels Studio SQLite database into an empty PostgreSQL DB.

Dry-run is the default. DATABASE_URL supplies the destination; it is never printed.
Application files, rendered videos, social encryption keys and deployment secrets
are deliberately outside this database-only migration.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import database

# Dependency order: users before sessions. Other current application tables have
# logical references, so every available table is copied unchanged before commit.
TABLES = (
    'users', 'sessions', 'mail_outbox', 'account_security', 'account_tokens', 'auth_rate_limits',
    'studio_workspaces', 'workspace_members', 'workspace_sessions', 'workspace_invites',
    'social_states', 'social_connections', 'social_connection_meta', 'social_targets', 'publish_jobs',
    'publish_options', 'publish_delivery', 'publish_requests',
    'metric_snapshots', 'agent_tasks', 'campaigns', 'campaign_tasks', 'brands',
    'billing_accounts', 'billing_workspaces', 'credit_ledger', 'credit_reservations', 'billing_events',
    'billing_invoices', 'billing_subscriptions', 'billing_checkouts',
    'render_jobs', 'render_workers', 'asset_archives', 'audit_events', 'verification_runs',
    'model_connections', 'model_routes', 'model_bridge_jobs', 'studio_drafts',
)
TABLE_SET = frozenset(TABLES)


class MigrationError(Exception):
    """Operator-readable error that never includes connection strings or row data."""


def quote_identifier(name):
    if not re.fullmatch(r'[a-z_][a-z0-9_]*', name):
        raise MigrationError('Unexpected table or column name; use a supported application schema.')
    return '"' + name + '"'


def fingerprint(path):
    result = {}
    for suffix in ('', '-wal', '-shm', '-journal'):
        file = Path(str(path) + suffix)
        if file.exists():
            if not file.is_file():
                raise MigrationError('SQLite source or a sidecar is not a regular file.')
            digest = hashlib.sha256()
            with file.open('rb') as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                    digest.update(chunk)
            result[suffix or 'database'] = {'bytes': file.stat().st_size, 'sha256': digest.hexdigest()}
    return result


def source_inventory(connection):
    objects = connection.execute("SELECT name,type FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
    tables = {name for name, kind in objects if kind == 'table'}
    if not {'users', 'sessions'}.issubset(tables):
        raise MigrationError('Source is not a supported AI Reels Studio account database.')
    if tables - TABLE_SET:
        raise MigrationError('Source contains unknown application tables; no data was copied: ' + ', '.join(sorted(tables - TABLE_SET)))
    if any(kind in ('view', 'trigger') for _, kind in objects):
        raise MigrationError('Source contains custom views or triggers; an explicit migration is required.')
    if connection.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
        raise MigrationError('SQLite integrity check failed; restore a verified backup first.')
    if connection.execute('PRAGMA foreign_key_check').fetchone() is not None:
        raise MigrationError('Source foreign-key validation failed; repair a copy before migration.')
    inventory = {}
    for name in TABLES:
        if name not in tables:
            continue
        columns = [r[1] for r in connection.execute('PRAGMA table_info('+quote_identifier(name)+')')]
        for column in columns:
            quote_identifier(column)
        rows = connection.execute('SELECT count(*) FROM '+quote_identifier(name)).fetchone()[0]
        inventory[name] = {'columns': columns, 'rows': rows}
    return inventory


def target_inventory(connection):
    # init_all uses unqualified table names. Refuse a search_path that would
    # initialize or populate a different schema from the one verified here.
    if connection.execute('SELECT current_schema()').fetchone()[0] != 'public':
        raise MigrationError('Destination must use the public schema; remove custom search_path settings.')
    existing = connection.execute('''SELECT table_schema,table_name,table_type FROM information_schema.tables
        WHERE table_schema NOT IN ('pg_catalog','information_schema')
        ORDER BY table_schema,table_name''').fetchall()
    if any(schema != 'public' or name not in TABLE_SET or kind != 'BASE TABLE'
           for schema, name, kind in existing):
        raise MigrationError('Destination contains unrelated tables or views. Use an empty dedicated PostgreSQL database.')
    if connection.execute("SELECT 1 FROM information_schema.triggers WHERE trigger_schema='public' LIMIT 1").fetchone():
        raise MigrationError('Destination contains custom triggers. Use an empty dedicated PostgreSQL database.')
    inventory = {}
    for _, name, _ in existing:
        columns = [r[0] for r in connection.execute('''SELECT column_name FROM information_schema.columns
            WHERE table_schema='public' AND table_name=? ORDER BY ordinal_position''', (name,)).fetchall()]
        rows = connection.execute('SELECT count(*) FROM public.'+quote_identifier(name)).fetchone()[0]
        if rows:
            raise MigrationError('Destination already contains application records. Nothing was merged or overwritten.')
        inventory[name] = {'columns': columns, 'rows': rows}
    return inventory


def validate_columns(source, target):
    for name, info in source.items():
        if name not in target:
            continue  # Missing tables are created only in explicit apply mode.
        if set(info['columns']) != set(target[name]['columns']):
            raise MigrationError('Schema columns do not match for '+name+'. An explicit schema upgrade is required.')


def initialize_target_schema():
    # Gateway initialization performs schema DDL with recover=False and does not
    # start HTTP, render or publishing workers. Its filesystem scratch location
    # is temporary so importing it cannot touch the source state volume.
    original = os.environ.get('STUDIO_STATE')
    try:
        with tempfile.TemporaryDirectory(prefix='studio-migration-schema-') as temp:
            os.environ['STUDIO_STATE'] = temp
            import gateway
            gateway.init_all()
    finally:
        if original is None:
            os.environ.pop('STUDIO_STATE', None)
        else:
            os.environ['STUDIO_STATE'] = original


def migrate(sqlite_path, apply=False):
    if database.backend() != 'postgres':
        raise MigrationError('Set DATABASE_URL to an empty PostgreSQL destination. Its value is not printed.')
    source_path = Path(sqlite_path).expanduser().resolve()
    if not source_path.is_file():
        raise MigrationError('SQLite source file does not exist.')
    original = fingerprint(source_path)
    if '-journal' in original and original['-journal']['bytes']:
        raise MigrationError('Source has a rollback journal. Stop cleanly or recover a separate backup before migration.')
    result = {
        'mode': 'apply' if apply else 'dry-run', 'applied': False,
        'source_sha256': original['database']['sha256'],
        'source_files': original, 'source_files_unchanged': False,
        'destination': 'PostgreSQL/public', 'media_copied': False,
        'statuses_changed': False, 'workers_started': False,
    }
    with tempfile.TemporaryDirectory(prefix='studio-sqlite-snapshot-') as temp:
        snapshot = Path(temp)/'source.sqlite'
        for suffix in ('', '-wal', '-shm'):
            file = Path(str(source_path)+suffix)
            if file.exists():
                shutil.copyfile(file, Path(str(snapshot)+suffix))
        if fingerprint(source_path) != original:
            raise MigrationError('SQLite files changed while taking the snapshot. Stop every gateway and worker before retrying.')
        connection = sqlite3.connect(snapshot.as_uri()+'?mode=ro', uri=True, timeout=10)
        try:
            connection.execute('PRAGMA query_only=ON')
            connection.execute('BEGIN')
            source = source_inventory(connection)
            result['source_rows'] = {name: info['rows'] for name, info in source.items()}
            with database.connect() as target:
                target.execute('SET TRANSACTION READ ONLY')
                present = target_inventory(target)
                validate_columns(source, present)
            if not apply:
                result['target_tables_to_create'] = [name for name in TABLES if name not in present]
                result['source_files_unchanged'] = fingerprint(source_path) == original
                if not result['source_files_unchanged']:
                    raise MigrationError('Source files changed during verification. Stop all application processes.')
                result['next_step'] = 'Back up state and keep both deployments stopped; rerun with --apply to copy records.'
                return result
            initialize_target_schema()
            with database.connect() as target:
                target.execute('BEGIN IMMEDIATE')
                # Also block writers that do not acquire our application advisory
                # lock, then repeat the empty-target check inside this transaction.
                target.execute('LOCK TABLE '+','.join('public.'+quote_identifier(t) for t in TABLES)+' IN ACCESS EXCLUSIVE MODE')
                present = target_inventory(target)
                validate_columns(source, present)
                if set(present) != TABLE_SET:
                    raise MigrationError('Destination schema initialization was incomplete.')
                copied = {}
                for name in TABLES:
                    if name not in source:
                        copied[name] = 0
                        continue
                    columns = source[name]['columns']
                    names = ','.join(quote_identifier(column) for column in columns)
                    select = connection.execute('SELECT '+names+' FROM '+quote_identifier(name))
                    statement = 'INSERT INTO public.'+quote_identifier(name)+'('+names+') VALUES('+','.join('?' for _ in columns)+')'
                    inserted = 0
                    while True:
                        batch = select.fetchmany(500)
                        if not batch:
                            break
                        target.executemany(statement, batch)
                        inserted += len(batch)
                    if inserted != source[name]['rows']:
                        raise MigrationError('Source row count changed unexpectedly; destination transaction was rolled back.')
                    copied[name] = inserted
                for name, expected in copied.items():
                    actual = target.execute('SELECT count(*) FROM public.'+quote_identifier(name)).fetchone()[0]
                    if actual != expected:
                        raise MigrationError('Destination row-count validation failed; transaction was rolled back.')
                if fingerprint(source_path) != original:
                    raise MigrationError('Original SQLite files changed during migration; destination transaction was rolled back.')
                result.update(copied_rows=copied, source_files_unchanged=True)
            # The context above has committed successfully before reporting apply.
            result.update(applied=True, copied_total=sum(copied.values()),
                          next_step='Move the complete state volume and preserve SOCIAL_TOKEN_KEY, STUDIO_SECRET_KEY and MODEL_CONNECTION_KEY before starting the destination. Keep the old deployment stopped.')
            return result
        finally:
            connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sqlite', required=True, help='Path to the stopped source accounts.sqlite file')
    parser.add_argument('--apply', action='store_true', help='Initialize the empty target schema and atomically copy rows')
    args = parser.parse_args()
    try:
        result = migrate(args.sqlite, apply=args.apply)
    except MigrationError as exc:
        print('Migration stopped: '+str(exc), file=sys.stderr)
        return 2
    except Exception as exc:
        # Database exceptions may contain row values or connection details. Do
        # not print the DSN, SQL parameters, token bytes, secrets or traceback.
        print('Migration stopped: '+type(exc).__name__+'. Check source integrity, target access and supported schema. The copy is atomic; verify the destination before retrying.', file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
