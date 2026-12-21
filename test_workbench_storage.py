"""Studio authoring state remains inside backup and schema migration scope."""
import importlib.util
from pathlib import Path
import sqlite3
import unittest

import backup_restore
import database
import studio_drafts
import studio_media
import test_backup_restore as prior_backup
from test_workbench_http import png_fixture


class WorkbenchStorage(unittest.TestCase):
    def setUp(self):
        self.h = prior_backup.BackupRestoreTests(methodName='runTest')
        self.h.setUp()
        self.addCleanup(self.h.tearDown)
        self.db = lambda: database.connect(self.h.state / 'accounts.sqlite')
        self.uid = 'a' * 32
        studio_drafts.initialize(self.db)
        self.asset = studio_media.upload(self.h.state, self.uid, png_fixture(), 'Owned source.png')
        self.draft = studio_drafts.save_draft(self.db, self.uid, {
            'document': {'settings': {'script': 'A complete script.', 'target_seconds': 30},
                         'scenes': [{'narration': 'A complete script.',
                                     'media_asset_id': self.asset['id']}]}})

    def test_encrypted_stopped_backup_restores_draft_and_media_bytes(self):
        self.h.create()
        target = self.h.folder / 'restored-studio'
        backup_restore.restore(self.h.archive, target, key=self.h.key, confirm_stopped=True)
        restored_db = lambda: database.connect(target / 'accounts.sqlite')
        self.assertEqual(studio_drafts.get_draft(restored_db, self.uid, self.draft['id']), self.draft)
        self.assertEqual(studio_media.get(target, self.uid, self.asset['id']), self.asset)
        self.assertEqual(studio_media.path(target, self.uid, self.asset['id']).read_bytes(), png_fixture())

    def test_current_migration_inventory_includes_the_new_draft_table(self):
        path = Path(__file__).parent / 'scripts/migrate_to_postgres.py'
        spec = importlib.util.spec_from_file_location('migration_v27_test', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertIn('studio_drafts', module.TABLE_SET)
        self.assertEqual(len(module.TABLES), 40)
        with sqlite3.connect(self.h.state / 'accounts.sqlite') as connection:
            inventory = module.source_inventory(connection)
        self.assertEqual(inventory['studio_drafts']['rows'], 1)
        self.assertIn('data_json', inventory['studio_drafts']['columns'])


if __name__ == '__main__':
    unittest.main()
