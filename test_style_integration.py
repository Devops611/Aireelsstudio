"""Style choices across preparation, queue identity, receipts and HTTP scopes.

Queue media is a state-machine fixture, not proof of encoded video quality.
The separately run media acceptance probe checks rendered pixels and audio.
HTTP tests compose the existing local harness without inheriting its tests;
outbound provider calls stay forbidden in every gateway process.
"""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlencode

import duration_render
import hyperframes_adapter
import projects
import render_queue
import style_catalog
import timeline
import visual_composer
import visual_sync


def request_body(mode=None):
    selected = {'narration': 'Keep every word of your story.',
                'visual_kind': 'voice', 'headline': 'Keep every word',
                'style_recipe_id': 603}
    if mode is not None:
        selected['style_recipe_mode'] = mode
    return {'script': 'Keep every word of your story.\nChoose your own model.',
            'storyboard': [selected,
                           {'narration': 'Choose your own model.',
                            'visual_kind': 'model', 'headline': 'Your model'}],
            'style': 'cinematic', 'target_seconds': 17,
            'pacing_mode': 'natural', 'language': 'en'}


def measured_fixture(spec):
    """A consistent speech/frame receipt with explicit authored subjects."""
    project = copy.deepcopy(render_queue._canonical_project(spec))
    samples = [48000] * len(project['scenes'])
    plan = duration_render.allocate_frames(samples,
        [scene['duration'] for scene in project['storyboard']],
        project['target_seconds'], project['pacing_mode'])
    project.update(plan.receipt(), container_duration=plan.receipt()['duration'])
    background, foreground = projects.STYLES[project.get('style', 'cinematic')]
    uploaded = project.get('reference_style') or {}
    background = uploaded.get('background', background)
    foreground = uploaded.get('foreground', foreground)
    records, cursor = [], 0
    for index, (text, scene) in enumerate(zip(project['scenes'], project['storyboard'])):
        visual = visual_composer.resolve_visual(text, scene, project.get('language', 'en'))
        captions = {'effective_mode': 'plain', 'timing_source': 'estimated_duration',
                    'precision': 'estimated', 'segments': [
                        {'start': 0., 'end': 1., 'text': text}]}
        record = visual_sync.scene_record(visual, captions, cursor,
                    plan.scene_frames[index], samples[index])
        reference = style_catalog.scene_reference(scene, background, foreground)
        if reference is not None:
            record['style_reference'] = reference
        records.append(record)
        cursor += plan.scene_frames[index]
    return project, visual_sync.build_report(project, records)


class StyleProjectContract(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.uid = 'a' * 32

    def test_preparation_keeps_complete_narration_and_derives_its_own_review(self):
        body = request_body()
        body['storyboard'][0].update(
            style_review={'title': 'Client invented a result', 'geometry_applied': True},
            style_reference={'id': 1, 'palette_applied': True})
        original = copy.deepcopy(body)
        prepared = projects.prepare_script(body)
        first, second = prepared['scenes']
        self.assertEqual([row['narration'] for row in prepared['scenes']],
                         [row['narration'] for row in body['storyboard']])
        self.assertEqual(first['style_recipe_mode'], 'reference')
        self.assertEqual(first['style_review']['id'], 603)
        self.assertEqual(first['style_review']['narration'], first['narration'])
        self.assertEqual(first['style_review']['mode'], 'reference')
        self.assertIs(first['style_review']['review_required'], True)
        self.assertIs(first['style_review']['geometry_applied'], False)
        self.assertNotEqual(first['style_review']['title'], 'Client invented a result')
        self.assertTrue(first['style_review']['original_subject'])
        self.assertNotIn('style_review', second)
        self.assertNotIn('style_recipe_id', second)
        project = projects.validate(self.root, self.uid, body)
        self.assertEqual(project['scenes'], body['script'].splitlines())
        self.assertEqual(project['storyboard'][0]['style_recipe_id'], 603)
        self.assertEqual(project['storyboard'][0]['style_recipe_mode'], 'reference')
        self.assertNotIn('style_review', project['storyboard'][0])
        self.assertNotIn('style_reference', project['storyboard'][0])
        self.assertEqual(body, original)

    def test_explicit_palette_preserves_subject_and_does_not_charge_for_native_3d(self):
        body = request_body('palette')
        project = projects.validate(self.root, self.uid, body)
        quote = projects.quote(self.root, self.uid, body)
        self.assertEqual((quote['credits'], quote['three_d_scenes']), (2, 0))
        self.assertEqual(render_queue.credit_cost(project), quote['credits'])
        self.assertEqual(project['storyboard'][0]['visual_kind'], 'voice')
        self.assertEqual(project['storyboard'][0]['headline'], 'Keep every word')
        self.assertEqual(project['storyboard'][0]['style_recipe_mode'], 'palette')

    def test_invalid_selection_is_rejected_at_preparation_quote_and_validation(self):
        invalid = [{'style_recipe_id': value}
                   for value in (None, True, False, 0, -1, 631, 603., '603', [], {})]
        invalid += [{'style_recipe_id': 603, 'style_recipe_mode': value}
                    for value in (None, False, 0, '', 'Palette', 'native3d', [], {})]
        invalid += [{'style_recipe_mode': 'palette'}, {'style_recipe_mode': 'reference'}]
        for selection in invalid:
            body = request_body()
            scene = body['storyboard'][0]
            scene.pop('style_recipe_id')
            scene.update(selection)
            for operation in (projects.prepare_script,
                    lambda x: projects.validate(self.root, self.uid, x),
                    lambda x: projects.quote(self.root, self.uid, x)):
                with self.subTest(selection=repr(selection), operation=operation), self.assertRaises(ValueError):
                    operation(body)

    def test_no_selection_keeps_pre_v26_canonical_shape_and_fingerprint(self):
        legacy = {'scenes': ['Keep every word.'], 'storyboard': [
            {'duration': 2, 'transition': 'slide', 'visual': 'grid',
             'visual_kind': 'voice', 'headline': 'Keep every word'}],
            'target_seconds': 17, 'pacing_mode': 'natural', 'speed': 0,
            'style': 'cinematic'}
        canonical = render_queue._canonical_project(legacy)
        self.assertEqual(set(canonical['storyboard'][0]),
            {'duration', 'transition', 'visual', 'visual_kind', 'headline'})
        # Recorded from the preserved v2.5 implementation, before integration.
        self.assertEqual(render_queue._request_hash(canonical),
            'cf3c02ec452177160ecfb8cd193a6b15345003ab86f179b64d6efb41e591aef9')
        prepared = projects.prepare_script({'script': 'Keep every word.',
                         'target_seconds': 17, 'pacing_mode': 'natural'})
        self.assertFalse(any(key.startswith('style_recipe') or key == 'style_review'
                             for key in prepared['scenes'][0]))

    def test_manifest_retains_selection_and_verified_receipt_without_rewriting_audio(self):
        project = projects.validate(self.root, self.uid, request_body('palette'))
        measured, report = measured_fixture(project)
        measured['visual_sync'] = report
        path = self.root / 'scene-manifest.json'
        hyperframes_adapter.export_scene_manifest(measured, path)
        manifest = json.loads(path.read_text())
        self.assertEqual(manifest['schema'], 'ai-reels-studio.scene-manifest.v2.7')
        self.assertEqual([scene['text'] for scene in manifest['scenes']], project['scenes'])
        self.assertEqual(manifest['scenes'][0]['style_recipe_id'], 603)
        self.assertEqual(manifest['scenes'][0]['style_recipe_mode'], 'palette')
        self.assertNotIn('style_recipe_id', manifest['scenes'][1])
        self.assertEqual(manifest['visual_sync'], report)
        self.assertEqual(manifest['actual_frames'], measured['actual_frames'])


class StyleReceiptBoundary(unittest.TestCase):
    def fixture(self, mode='palette', recipe=603, uploaded=None):
        body = request_body(mode)
        body['storyboard'][0]['style_recipe_id'] = recipe
        project = {'scenes': body['script'].splitlines(),
                   'storyboard': body['storyboard'], 'style': 'cinematic',
                   'target_seconds': 17, 'pacing_mode': 'natural'}
        if uploaded is not None:
            project['reference_style'] = uploaded
        return measured_fixture(project)

    def test_reference_mode_keeps_uploaded_project_palette_and_no_geometry_claim(self):
        project, report = self.fixture('reference', uploaded={
            'background': 'E6E6E6', 'foreground': '123456'})
        receipt = report['scenes'][0]['style_reference']
        self.assertEqual((receipt['background'], receipt['foreground']), ('E6E6E6', '123456'))
        self.assertEqual(receipt['direction_status'], 'reference_only')
        self.assertIs(receipt['palette_applied'], False)
        self.assertIs(receipt['geometry_applied'], False)
        self.assertNotIn('style_reference', report['scenes'][1])
        self.assertIs(visual_sync.validate_report(report, project), report)

    def test_missing_modified_or_forged_style_receipts_are_rejected(self):
        project, valid = self.fixture()
        mutations = [
            lambda row: row.pop('style_reference'),
            lambda row: row.update(style_reference=None),
            lambda row: row.update(style_reference=[]),
            lambda row: row['style_reference'].update(id=630),
            lambda row: row['style_reference'].update(id=603.),
            lambda row: row['style_reference'].update(title='A different recipe'),
            lambda row: row['style_reference'].update(mode='reference'),
            lambda row: row['style_reference'].update(source_url='https://example.test/fake'),
            lambda row: row['style_reference'].update(source_revision='0' * 40),
            lambda row: row['style_reference'].update(background='FF00FF'),
            lambda row: row['style_reference'].update(foreground='00FF00'),
            lambda row: row['style_reference'].update(palette_applied=False),
            lambda row: row['style_reference'].update(palette_applied=1),
            lambda row: row['style_reference'].update(contrast_adjusted=int(row['style_reference']['contrast_adjusted'])),
            lambda row: row['style_reference'].update(geometry_applied=True),
            lambda row: row['style_reference'].update(geometry_applied=0),
            lambda row: row['style_reference'].update(direction_status='rendered'),
            lambda row: row['style_reference'].update(lighting_applied=True),
        ]
        for index, mutate in enumerate(mutations):
            report = copy.deepcopy(valid)
            mutate(report['scenes'][0])
            with self.subTest(mutation=index), self.assertRaises(ValueError):
                visual_sync.validate_report(report, project)
        unselected = copy.deepcopy(valid)
        unselected['scenes'][1]['style_reference'] = copy.deepcopy(valid['scenes'][0]['style_reference'])
        with self.assertRaises(ValueError):
            visual_sync.validate_report(unselected, project)

    def test_receipt_id_cannot_use_boolean_equal_to_numeric_id(self):
        project, report = self.fixture(recipe=1)
        report['scenes'][0]['style_reference']['id'] = True
        with self.assertRaises(ValueError):
            visual_sync.validate_report(report, project)

    def test_changed_saved_selection_invalidates_an_otherwise_valid_receipt(self):
        project, report = self.fixture('reference')
        for change in ({'style_recipe_id': 528}, {'style_recipe_mode': 'palette'}):
            changed = copy.deepcopy(project)
            changed['storyboard'][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                visual_sync.validate_report(report, changed)


class StyleQueueBoundary(unittest.TestCase):
    def setUp(self):
        # Composition avoids collecting all PacingQueueTests a second time.
        import test_pacing_queue
        self.h = test_pacing_queue.PacingQueueTests(methodName='runTest')
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()

    def test_invalid_direct_queue_selection_never_reserves_a_credit(self):
        for scene in ({'style_recipe_id': True}, {'style_recipe_id': 631},
                      {'style_recipe_id': '603'}, {'style_recipe_mode': 'palette'},
                      {'style_recipe_id': 603, 'style_recipe_mode': 'native3d'}):
            with self.subTest(scene=scene), self.assertRaises(ValueError):
                self.h.enqueue({'scenes': ['Keep every word.'], 'storyboard': [scene],
                                'target_seconds': 17, 'pacing_mode': 'natural'})
        self.assertEqual(render_queue.list_jobs(self.h.db, self.h.uid), [])
        self.assertEqual((self.h.account()['used'], self.h.account()['reserved']), (0, 0))

    def test_default_reference_replay_is_same_job_but_id_or_mode_changes_are_not(self):
        body = request_body()
        first = projects.submit(self.h.db, self.h.root, self.h.uid, body, 'style-choice')
        explicit = copy.deepcopy(body)
        explicit['storyboard'][0]['style_recipe_mode'] = 'reference'
        explicit['storyboard'][0]['style_review'] = {'geometry_applied': True}
        replay = projects.submit(self.h.db, self.h.root, self.h.uid, explicit, 'style-choice')
        self.assertEqual(first['id'], replay['id'])
        for change in ({'style_recipe_id': 528}, {'style_recipe_mode': 'palette'}):
            changed = copy.deepcopy(explicit)
            changed['storyboard'][0].update(change)
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'Idempotency'):
                projects.submit(self.h.db, self.h.root, self.h.uid, changed, 'style-choice')
        with self.h.db() as connection:
            stored = json.loads(connection.execute('SELECT spec FROM render_jobs WHERE id=?',
                                                    (first['id'],)).fetchone()[0])
        self.assertEqual(stored['storyboard'][0]['style_recipe_mode'], 'reference')
        self.assertNotIn('style_review', stored['storyboard'][0])
        self.assertEqual((self.h.account()['used'], self.h.account()['reserved']), (0, 2))

    def test_selected_recipe_requires_receipt_and_captures_only_after_valid_completion(self):
        job, folder = self.h.attempt(**request_body('palette'))
        project, report = measured_fixture(job['spec'])
        result = {key: project[key] for key in render_queue.TIMING_FIELDS}
        result.update(attempt_dir=str(folder), output_resolution='1080x1920')
        # A worker unaware of style metadata must not silently deliver default colors.
        self.h.assert_rejected(job, folder, result)
        missing_scene = copy.deepcopy(report)
        missing_scene['scenes'][0].pop('style_reference')
        self.h.assert_rejected(job, folder, dict(result, visual_sync=missing_scene))
        forged = copy.deepcopy(report)
        forged['scenes'][0]['style_reference']['geometry_applied'] = True
        self.h.assert_rejected(job, folder, dict(result, visual_sync=forged))
        self.assertEqual(self.h.account()['reserved'], 2)
        result['visual_sync'] = report
        self.assertTrue(render_queue.complete(self.h.db, job['id'], job['lease_token'],
                                             result, self.h.root))
        self.assertFalse(render_queue.complete(self.h.db, job['id'], job['lease_token'],
                                              result, self.h.root))
        self.assertEqual((self.h.account()['used'], self.h.account()['reserved']), (2, 0))
        public = render_queue.get_job(self.h.db, self.h.uid, job['id'])
        saved = json.loads((folder.parent / 'project.json').read_text())
        self.assertEqual(public['visual_sync'], report)
        self.assertEqual(saved['visual_sync'], report)
        self.assertEqual(saved['storyboard'][0]['style_recipe_id'], 603)

    def test_no_selected_recipe_keeps_legacy_worker_completion_compatible(self):
        job, folder = self.h.attempt()
        self.assertTrue(render_queue.complete(self.h.db, job['id'], job['lease_token'],
                                             self.h.receipt(folder), self.h.root))
        self.assertEqual((self.h.account()['used'], self.h.account()['reserved']), (1, 0))


class StyleLibraryHTTP(unittest.TestCase):
    def setUp(self):
        # Do not subclass V20HTTP: this module tests only new style integration.
        import test_v20_http
        self.h = test_v20_http.V20HTTP(methodName='runTest')
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()
        self.addCleanup(self.h.tearDown)

    def test_authenticated_catalog_search_details_pagination_and_strict_inputs(self):
        h = self.h
        for path in ('/api/style-library', '/api/style-library/603'):
            h.expect(401, path)
        user = h.register('style-reader', verified=True)
        catalog = h.expect(200, '/api/style-library', user=user)
        self.assertEqual((catalog['catalog_total'], catalog['total'], catalog['page'], catalog['limit']),
                         (630, 630, 1, 12))
        self.assertEqual(len(catalog['items']), 12)
        self.assertTrue(catalog['has_more'])
        detail = h.expect(200, '/api/style-library/603', user=user)
        self.assertEqual(detail['id'], 603)
        for field in ('construction', 'surface', 'lighting', 'movement', 'original_subject'):
            self.assertTrue(detail[field])
        self.assertEqual(len(detail['palette']), 5)
        filtered = h.expect(200, '/api/style-library?' + urlencode(
                            {'q': 'clay', 'family': detail['family'], 'limit': 24}), user=user)
        self.assertGreater(filtered['total'], 0)
        self.assertTrue(all(row['family'] == detail['family'] for row in filtered['items']))
        first = h.expect(200, '/api/style-library?limit=1&page=1', user=user)
        second = h.expect(200, '/api/style-library?limit=1&page=2', user=user)
        self.assertNotEqual(first['items'][0]['id'], second['items'][0]['id'])
        self.assertEqual(h.expect(200, '/api/style-library?page=1000', user=user)['items'], [])
        for number in (1, 630):
            self.assertEqual(h.expect(200, f'/api/style-library/{number}', user=user)['id'], number)
        invalid_queries = ['page=0', 'page=1001', 'page=x', 'page=1.5',
                           'limit=0', 'limit=25', 'limit=true', 'limit=1.5',
                           'family=unknown-style-family', 'page=1&page=2',
                           'q=clay&q=neon', 'ignored=true',
                           urlencode({'q': 'x' * 121})]
        for query in invalid_queries:
            with self.subTest(query=query):
                h.expect(400, '/api/style-library?' + query, user=user)
        for identifier in ('0', '631', 'true', '603.0', '-1'):
            with self.subTest(identifier=identifier):
                h.expect(400, '/api/style-library/' + identifier, user=user)

    def test_viewer_can_browse_but_cannot_prepare_or_render_and_revocation_is_immediate(self):
        h = self.h
        owner = h.register('style-owner', verified=True)
        viewer = h.register('style-viewer', verified=True)
        workspace = h.team(owner, 'Style review team')
        h.join(owner, workspace, viewer, 'viewer')
        for path in ('/api/style-library', '/api/style-library/603'):
            h.expect(200, path, user=viewer, workspace=workspace)
            h.expect(409, path, user=viewer, workspace=viewer['id'])
        for path in ('/api/script/prepare', '/api/projects'):
            h.expect(403, path, request_body(), user=viewer, workspace=workspace)
        h.expect(200, '/api/workspaces/member', {'member': viewer['id'], 'role': 'remove'},
                 user=owner, workspace=workspace)
        for path in ('/api/style-library', '/api/style-library/603'):
            h.expect(403, path, user=viewer, workspace=workspace)
        h.expect(200, '/api/workspaces/switch', {'workspace': viewer['id']}, user=viewer)
        h.expect(200, '/api/style-library', user=viewer, workspace=viewer['id'])
        h.expect(409, '/api/style-library', user=viewer, workspace=workspace)

    def test_http_preparation_quote_and_idempotent_queue_preserve_selected_scene(self):
        h = self.h
        user = h.register('style-author', verified=True)
        body = request_body('palette')
        prepared = h.expect(200, '/api/script/prepare', body, user=user)
        self.assertEqual(prepared['scenes'][0]['style_review']['id'], 603)
        self.assertEqual(prepared['scenes'][0]['style_review']['mode'], 'palette')
        body['storyboard'] = prepared['scenes']
        quote = h.expect(200, '/api/projects/quote', body, user=user)
        self.assertEqual(quote['credits'], 2)
        headers = {'Idempotency-Key': 'style-http-roundtrip'}
        first = h.expect(201, '/api/projects', body, user=user, headers=headers)
        replay = h.expect(201, '/api/projects', body, user=user, headers=headers)
        self.assertEqual(first['id'], replay['id'])
        self.assertEqual(first['scenes'], body['script'].splitlines())
        self.assertEqual(first['storyboard'][0]['style_recipe_id'], 603)
        self.assertEqual(first['storyboard'][0]['style_recipe_mode'], 'palette')
        self.assertNotIn('style_review', first['storyboard'][0])
        changed = copy.deepcopy(body)
        changed['storyboard'][0]['style_recipe_id'] = 528
        h.expect(400, '/api/projects', changed, user=user, headers=headers)
        invalid = copy.deepcopy(body)
        invalid['storyboard'][0]['style_recipe_id'] = True
        h.expect(400, '/api/projects', invalid, user=user)
        jobs = h.expect(200, '/api/projects', user=user)
        self.assertEqual([job['id'] for job in jobs], [first['id']])
        account = h.expect(200, '/api/billing', user=user)
        self.assertEqual((account['used'], account['reserved']), (0, 2))


if __name__ == '__main__':
    unittest.main()
