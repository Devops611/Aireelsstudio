"""Connection lifetime and transactional migration guarantees for local mode."""
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database


class DatabaseLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/'accounts.sqlite'
        self.env = patch.dict(os.environ, {'DATABASE_URL': ''})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_connection_closes_and_commits_after_success(self):
        connection = database.connect(self.path)
        with connection as c:
            c.execute('CREATE TABLE sample(id TEXT PRIMARY KEY,value TEXT)')
            c.execute('INSERT INTO sample VALUES(?,?)', ('one', 'committed'))
        self.assertTrue(connection.closed)
        with self.assertRaises(sqlite3.ProgrammingError):
            connection.raw.execute('SELECT 1')
        with database.connect(self.path) as c:
            self.assertEqual(c.execute('SELECT value FROM sample WHERE id=?', ('one',)).fetchone(), ('committed',))

    def test_connection_closes_and_rolls_back_after_exception(self):
        with database.connect(self.path) as c:
            c.execute('CREATE TABLE sample(id TEXT PRIMARY KEY,value TEXT)')
        connection = database.connect(self.path)
        with self.assertRaisesRegex(RuntimeError, 'abort'):
            with connection as c:
                c.execute('BEGIN IMMEDIATE')
                c.execute('INSERT INTO sample VALUES(?,?)', ('one', 'must not commit'))
                raise RuntimeError('abort')
        self.assertTrue(connection.closed)
        with database.connect(self.path) as c:
            c.execute('BEGIN IMMEDIATE')
            self.assertEqual(c.execute('SELECT count(*) FROM sample').fetchone()[0], 0)
            c.execute('INSERT INTO sample VALUES(?,?)', ('two', 'next writer succeeds'))

    def test_schema_script_does_not_commit_surrounding_transaction(self):
        with self.assertRaises(RuntimeError):
            with database.connect(self.path) as c:
                c.execute('BEGIN IMMEDIATE')
                c.executescript('CREATE TABLE migrated(id TEXT PRIMARY KEY); INSERT INTO migrated VALUES(\'temporary\');')
                raise RuntimeError('Migration validation failed')
        with database.connect(self.path) as c:
            self.assertIsNone(c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='migrated'").fetchone())

    def test_database_url_does_not_silently_fall_back_to_sqlite(self):
        with patch.dict(os.environ, {'DATABASE_URL': 'mysql://unsupported/db'}):
            with self.assertRaisesRegex(ValueError, 'PostgreSQL'):
                database.connect(self.path)
        self.assertFalse(self.path.exists())


if __name__ == '__main__':
    unittest.main()
