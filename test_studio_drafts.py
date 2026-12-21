"""Durable authoring storage: isolation, unfinished edits and write conflicts."""
import concurrent.futures
import copy
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import database
import studio_drafts
import workspaces
from test_workspaces import WorkspaceFixture


def document():
    return {'settings': {'title': 'A story in progress', 'script': 'A newer script\nশুরু করুন।',
                         'target_seconds': 240, 'pacing_mode': 'natural'},
            'scenes': [{'narration': 'The scene is still being edited.', 'duration': 3,
                        'visual_kind': 'voice', 'headline': 'Keep every word',
                        'style_recipe_id': 603, 'style_recipe_mode': 'palette',
                        'media_asset_id': 'c' * 32, 'media_fit': 'contain', 'media_start': 2.5},
                       {'narration': ''}]}


class StudioDraftTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        environment = patch.dict(os.environ, {'DATABASE_URL': ''})
        environment.start()
        self.addCleanup(environment.stop)
        self.db = lambda: database.connect(self.root / 'drafts.sqlite')
        database.configure(self.db)
        studio_drafts.initialize(self.db)
        self.uid = 'a' * 32
        self.other = 'b' * 32

    def save(self, value=None, **kwargs):
        return studio_drafts.save_draft(self.db, self.uid,
                                        {'document': document() if value is None else value, **kwargs})

    def test_roundtrip_preserves_unfinished_script_scenes_and_authored_text(self):
        value = document()
        value['settings']['script'] = '\n  A changed full script.\nবাংলা লেখা  '
        original = copy.deepcopy(value)
        saved = self.save(value)
        self.assertEqual(saved['revision'], 1)
        self.assertEqual(saved['document']['settings']['script'], value['settings']['script'])
        self.assertEqual(saved['document']['scenes'][0]['narration'], value['scenes'][0]['narration'])
        self.assertEqual(saved['document']['scenes'][1]['narration'], '')
        self.assertEqual(saved['document']['scenes'][0]['media_asset_id'], 'c' * 32)
        self.assertEqual(saved['document']['scenes'][0]['style_recipe_mode'], 'palette')
        self.assertEqual(value, original)
        self.assertEqual(studio_drafts.get_draft(self.db, self.uid, saved['id']), saved)
        self.assertNotIn('uid', saved)

    def test_empty_draft_and_incomplete_target_are_savable(self):
        saved = self.save({'settings': {'title': '', 'script': '', 'target_seconds': ''}, 'scenes': []})
        self.assertEqual(saved['title'], 'Untitled project')
        self.assertEqual(saved['document']['settings']['title'], '')
        self.assertIsNone(saved['document']['settings']['target_seconds'])
        self.assertEqual(saved['document']['settings']['script'], '')
        self.assertEqual(saved['document']['scenes'], [])

    def test_unfinished_scene_minima_can_exceed_target_without_rendering(self):
        saved = self.save({'settings': {'target_seconds': 1},
                           'scenes': [{'duration': 100}, {'duration': 200}]})
        self.assertEqual([s['duration'] for s in saved['document']['scenes']], [100, 200])
        self.assertNotIn('status', saved)

    def test_initialize_is_idempotent_and_drafts_survive_reopen(self):
        saved = self.save()
        studio_drafts.initialize(self.db)
        reopened = lambda: database.connect(self.root / 'drafts.sqlite')
        self.assertEqual(studio_drafts.get_draft(reopened, self.uid, saved['id']), saved)

    def test_lists_only_workspace_summaries_in_recency_order(self):
        with patch('studio_drafts.time.time', return_value=100):
            first = self.save()
        with patch('studio_drafts.time.time', return_value=200):
            second = self.save(title='Newer')
            studio_drafts.save_draft(self.db, self.other, {'document': document(), 'title': 'Other workspace'})
        rows = studio_drafts.list_drafts(self.db, self.uid)
        self.assertEqual([r['id'] for r in rows], [second['id'], first['id']])
        self.assertEqual(rows[0]['scene_count'], 2)
        self.assertNotIn('document', rows[0])
        self.assertNotIn('uid', rows[0])
        self.assertNotIn('script', json.dumps(rows))

    def test_crossworkspace_get_update_and_unknown_id_use_same_notfound(self):
        saved = self.save()
        for uid, did in ((self.other, saved['id']), (self.uid, '0' * 32)):
            with self.subTest(uid=uid):
                with self.assertRaises(studio_drafts.NotFoundError) as read_error:
                    studio_drafts.get_draft(self.db, uid, did)
                with self.assertRaises(studio_drafts.NotFoundError) as write_error:
                    studio_drafts.save_draft(self.db, uid, {'id': did, 'expected_revision': 1, 'document': document()})
                self.assertEqual(str(read_error.exception), str(write_error.exception))
        self.assertEqual(studio_drafts.get_draft(self.db, self.uid, saved['id']), saved)

    def test_update_advances_revision_and_preserves_created_time(self):
        with patch('studio_drafts.time.time', return_value=100):
            first = self.save()
        with patch('studio_drafts.time.time', return_value=300):
            changed = self.save(id=first['id'], expected_revision=1, title='Changed title')
        self.assertEqual((changed['id'], changed['revision']), (first['id'], 2))
        self.assertEqual((changed['created_at'], changed['updated_at']), (100, 300))
        self.assertEqual(changed['document']['settings']['title'], 'Changed title')
        self.assertEqual(len(studio_drafts.list_drafts(self.db, self.uid)), 1)

    def test_stale_update_does_not_destroy_newer_authoring(self):
        first = self.save()
        newer = self.save(id=first['id'], expected_revision=1, title='Keep this newer edit')
        with self.assertRaises(studio_drafts.ConflictError):
            self.save(id=first['id'], expected_revision=1, title='A stale tab')
        self.assertEqual(studio_drafts.get_draft(self.db, self.uid, first['id']), newer)

    def test_concurrent_updates_have_exactly_one_winner(self):
        first = self.save()
        barrier = threading.Barrier(2)
        def update(title):
            barrier.wait(timeout=5)
            try:
                return self.save(id=first['id'], expected_revision=1, title=title)
            except studio_drafts.ConflictError:
                return None
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(update, ('First window', 'Second window')))
        winners = [result for result in results if result is not None]
        self.assertEqual(len(winners), 1)
        self.assertEqual(winners[0]['revision'], 2)
        self.assertEqual(studio_drafts.get_draft(self.db, self.uid, first['id']), winners[0])

    def test_required_revision_is_strict_and_new_writes_do_not_upsert(self):
        first = self.save()
        for bad in (None, False, 0, -1, 1.0, '1', 2_147_483_647):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                self.save(id=first['id'], expected_revision=bad)
        with self.assertRaises(ValueError):
            self.save(id=first['id'])
        for bad in (None, False, -1, 1, 0.0):
            with self.subTest(new_revision=bad), self.assertRaises(ValueError):
                self.save(expected_revision=bad)
        self.assertEqual(self.save(expected_revision=0)['revision'], 1)
        self.assertEqual(studio_drafts.get_draft(self.db, self.uid, first['id'])['revision'], 1)

    def test_rejects_unknown_credentials_and_render_provenance_at_every_level(self):
        for key in ('api_key', 'access_token', 'model_source', 'status', 'uid'):
            with self.subTest(key=key):
                with self.assertRaises(ValueError):
                    studio_drafts.save_draft(self.db, self.uid, {'document': document(), key: 'secret'})
                for location in ('document', 'settings', 'scene'):
                    value = document()
                    target = value if location == 'document' else value['settings'] if location == 'settings' else value['scenes'][0]
                    target[key] = 'secret'
                    with self.assertRaises(ValueError):
                        self.save(value)
        self.assertEqual(studio_drafts.list_drafts(self.db, self.uid), [])

    def test_script_scene_title_and_headline_bounds_reject_without_truncation(self):
        cases = [('script', 'x' * 12001), ('title', 'x' * 101)]
        for key, value in cases:
            body = document(); body['settings'][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.save(body)
        for key, length in (('narration', 301), ('headline', 73)):
            body = document(); body['scenes'][0][key] = 'x' * length
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.save(body)
        body = document(); body['scenes'] = [{'narration': 'x'}] * 41
        with self.assertRaises(ValueError):
            self.save(body)
        body = {'settings': {'script': '😀' * 12000}, 'scenes': [{'narration': '😀' * 300}] * 40}
        saved = self.save(body)
        self.assertEqual(len(saved['document']['settings']['script']), 12000)
        self.assertEqual(len(saved['document']['scenes']), 40)

    def test_nonfinite_boolean_and_coerced_numeric_values_are_rejected(self):
        for key in ('speed', 'voice_volume', 'music_volume'):
            for bad in (float('nan'), float('inf'), -float('inf'), True, '1', 10 ** 1000):
                body = document(); body['settings'][key] = bad
                with self.subTest(key=key, type=type(bad).__name__), self.assertRaises(ValueError):
                    self.save(body)
        for key in ('duration', 'media_start'):
            for bad in (float('nan'), float('inf'), True, '1', -1, 241, 10 ** 1000):
                body = document(); body['scenes'][0][key] = bad
                with self.subTest(scene=key, type=type(bad).__name__), self.assertRaises(ValueError):
                    self.save(body)
        for bad in (False, '30', 30.0, 0, 241, float('nan')):
            body = document(); body['settings']['target_seconds'] = bad
            with self.subTest(target=bad), self.assertRaises(ValueError):
                self.save(body)

    def test_bad_identifiers_enums_and_control_characters_are_rejected(self):
        for key, bad in (('reference_style', '../secret'), ('music', 1), ('sfx', 'true'),
                         ('caption_mode', 'verified'), ('voice_provider', 'anything'),
                         ('title', 'two\nlines'), ('script', '\x00'), ('script', '\ud800')):
            value = document(); value['settings'][key] = bad
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.save(value)
        for key, bad in (('media_asset_id', 'https://example.test/a.mp4'), ('media_fit', 'stretch'),
                         ('style_recipe_id', True), ('style_recipe_id', 631),
                         ('visual_kind', 'unbounded footage'), ('headline', '\n')):
            value = document(); value['scenes'][0][key] = bad
            with self.subTest(scene_key=key), self.assertRaises(ValueError):
                self.save(value)
        for bad in ('../../state', '', None, 123):
            with self.subTest(identifier=bad), self.assertRaises(ValueError):
                studio_drafts.get_draft(self.db, self.uid, bad)

    def test_storage_limit_still_allows_revision_updates(self):
        with patch('studio_drafts.MAX_DRAFTS', 2):
            first = self.save()
            self.save()
            with self.assertRaises(ValueError):
                self.save()
            updated = self.save(id=first['id'], expected_revision=1, title='Updated within limit')
            self.assertEqual(updated['revision'], 2)
            self.assertEqual(len(studio_drafts.list_drafts(self.db, self.uid)), 2)

    def test_returned_data_cannot_mutate_persisted_document(self):
        saved = self.save()
        did = saved['id']
        saved['document']['settings']['script'] = 'Caller mutation'
        saved['document']['scenes'].clear()
        persisted = studio_drafts.get_draft(self.db, self.uid, did)
        self.assertEqual(persisted['document']['settings']['script'], document()['settings']['script'])
        self.assertEqual(len(persisted['document']['scenes']), 2)


class StudioDraftAuthorizationTests(WorkspaceFixture):
    def setUp(self):
        super().setUp()
        studio_drafts.initialize(self.db)

    def test_revoked_editor_cannot_save_with_old_factory(self):
        self.join('editor')
        actor = self.users['editor']
        factory = workspaces.scoped_db(self.db, actor, self.wid, 'content.write')
        saved = studio_drafts.save_draft(factory, self.wid, {'document': document()})
        workspaces.update_member(self.db, self.owner, self.wid, actor)
        with self.assertRaises(PermissionError):
            studio_drafts.save_draft(factory, self.wid, {'id': saved['id'], 'expected_revision': 1, 'document': document()})
        self.assertEqual(studio_drafts.get_draft(self.db, self.wid, saved['id']), saved)

    def test_viewer_can_read_but_cannot_create_a_draft(self):
        self.join('viewer')
        saved = studio_drafts.save_draft(workspaces.scoped_db(self.db, self.owner, self.wid, 'content.write'),
                                         self.wid, {'document': document()})
        read = workspaces.scoped_db(self.db, self.users['viewer'], self.wid, 'read')
        self.assertEqual(studio_drafts.get_draft(read, self.wid, saved['id']), saved)
        write = workspaces.scoped_db(self.db, self.users['viewer'], self.wid, 'content.write')
        with self.assertRaises(PermissionError):
            studio_drafts.save_draft(write, self.wid, {'document': document()})

    def test_session_workspace_switch_blocks_delayed_save(self):
        self.join('editor')
        actor = self.users['editor']; session = self.sessions['editor']
        workspaces.switch(self.db, actor, session, self.wid)
        factory = workspaces.scoped_db(self.db, actor, self.wid, 'content.write', session_hash=session)
        saved = studio_drafts.save_draft(factory, self.wid, {'document': document()})
        workspaces.switch(self.db, actor, session, actor)
        with self.assertRaises(PermissionError):
            studio_drafts.save_draft(factory, self.wid, {'id': saved['id'], 'expected_revision': 1, 'document': document()})
        self.assertEqual(studio_drafts.get_draft(self.db, self.wid, saved['id']), saved)


if __name__ == '__main__':
    unittest.main()
