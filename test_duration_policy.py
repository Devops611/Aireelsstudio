"""v2.2 duration/script boundaries and real SQLite queue accounting contracts."""
import io
import json
import math
import os
import re
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import billing
import database
import director
import duration_policy as policy
import projects
import render_queue as queue
import timeline


class ScriptAndTimelineTests(unittest.TestCase):
    def test_target_is_an_integer_from_one_to_240_without_coercion(self):
        self.assertEqual((policy.MAX_VIDEO_SECONDS, policy.FPS), (240, 30))
        self.assertEqual((policy.MAX_SCRIPT_CHARS, policy.MAX_SCENE_CHARS, policy.MAX_SCENES), (12000, 300, 40))
        for value in (1, 17, 239, 240):
            self.assertEqual(policy.validate_target(value), value)
        self.assertIsNone(policy.validate_target(None))
        for value in (0, -1, 241, 10**500, True, False, 1.0, 240.0, '240', '', 'auto',
                      float('nan'), float('inf'), -float('inf'), [], {}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                policy.validate_target(value)
        with self.assertRaises(ValueError):
            policy.validate_target(None, allow_auto=False)

    def test_legacy_short_lines_keep_scene_boundaries_and_quotes(self):
        text = '  First "quoted" line.\r\n\nSecond বাংলা বাক্য।\n  Third: don\'t drop words!  '
        self.assertEqual(policy.split_script(text),
                         ['First "quoted" line.', 'Second বাংলা বাক্য।', "Third: don't drop words!"])
        self.assertEqual(policy.split_script('x'*300), ['x'*300])

    def test_long_continuous_script_keeps_every_word_and_character(self):
        text = ' '.join(f'Idea {i}: "Keep this full sentence, including word-{i}." বাংলা কথাও থাকুক।'
                        for i in range(80))
        scenes = policy.split_script(text)
        self.assertGreater(len(scenes), 1)
        self.assertLessEqual(len(scenes), 40)
        self.assertTrue(all(1 <= len(scene) <= 300 for scene in scenes))
        self.assertEqual(' '.join(scenes).split(), text.split())
        self.assertEqual(re.sub(r'\s', '', ''.join(scenes)), re.sub(r'\s', '', text))

    def test_maximum_script_and_many_paragraphs_are_preserved(self):
        text = 'word '*2400
        self.assertEqual(len(text), 12000)
        scenes = policy.split_script(text)
        self.assertEqual(len(scenes), 40)
        self.assertEqual(' '.join(scenes).split(), text.split())
        paragraphs = '\n'.join(f'Keep paragraph {i}.' for i in range(100))
        regrouped = policy.split_script(paragraphs)
        self.assertLessEqual(len(regrouped), 40)
        self.assertEqual(' '.join(regrouped).split(), paragraphs.split())
        for invalid in (text+'x', '', '   ', None, True, 'Bad\0text'):
            with self.subTest(invalid_type=type(invalid).__name__), self.assertRaises(ValueError):
                policy.split_script(invalid)

    def test_capacity_failures_reject_instead_of_dropping_tail_text(self):
        with self.assertRaisesRegex(ValueError, '300'):
            policy.split_script('x'*301)
        # Two 151-character words cannot occupy one 300-character scene.
        too_many_indivisible_words = ' '.join(['x'*151]*41)
        self.assertLess(len(too_many_indivisible_words), 12000)
        with self.assertRaisesRegex(ValueError, '40'):
            policy.split_script(too_many_indivisible_words)
        self.assertEqual(len(policy.validate_scenes(['x'*300]*40)), 40)
        for scenes in (['x']*41, ['x'*301], [None], [], ['']):
            with self.subTest(scenes_type=type(scenes).__name__), self.assertRaises(ValueError):
                policy.validate_scenes(scenes)

    def test_timeline_minima_have_fixed_cap_and_strict_numeric_types(self):
        for value in (0, 239, 240, 0.5):
            self.assertEqual(timeline.validate([{'duration': value}], 1)[0]['duration'], value)
        self.assertEqual(sum(row['duration'] for row in timeline.validate(
            [{'duration': 119.5}, {'duration': 120.5}], 2, 240)), 240)
        for value in (241, -1, True, False, '240', None, float('nan'), float('inf'), [], {}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                timeline.validate([{'duration': value}], 1)
        for environment_limit in ('999999', '300', 'not-a-number', '1'):
            with self.subTest(environment_limit=environment_limit), patch.dict(os.environ, {'MAX_TIMELINE_SECONDS': environment_limit}):
                with self.assertRaisesRegex(ValueError, '240'):
                    timeline.validate([{'duration': 120}, {'duration': 121}], 2)
                self.assertEqual(timeline.validate([{'duration': 240}], 1)[0]['duration'], 240)
        with self.assertRaisesRegex(ValueError, '239'):
            timeline.validate([{'duration': 120}, {'duration': 120}], 2, 239)
        with self.assertRaises(ValueError):
            timeline.validate([{}, {}], 1)


class ProjectAndQueueDurationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.environment = patch.dict(os.environ, {'DATABASE_URL': '', 'BILLING_MODE': 'sandbox',
                                                   'MAX_TIMELINE_SECONDS': '999999',
                                                   'RENDER_LEASE_SECONDS': '60', 'RENDER_MAX_ATTEMPTS': '3'})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.db = lambda: database.connect(self.root/'accounts.sqlite')
        database.configure(self.db)
        billing.init(self.db)
        queue.init(self.db)
        self.uid = uuid.uuid4().hex
        billing.ensure_account(self.db, self.uid)
        billing.sandbox_switch(self.db, self.uid, 'agency')

    def input(self, **changes):
        return {'title': 'One complete video', 'script': 'A complete sentence.',
                'style': 'minimal', 'target_seconds': 17, **changes}

    def account(self):
        return billing.account(self.db, self.uid)

    def enqueue_raw(self, value, key=None):
        with self.db() as connection:
            connection.execute('BEGIN IMMEDIATE')
            return queue.enqueue(connection, self.uid, value, key)

    def attempt(self, target=239):
        item = projects.submit(self.db, self.root, self.uid, self.input(target_seconds=target))
        claimed = queue.claim(self.db, 'duration-fixture')
        folder = queue.attempt_directory(self.root, self.uid, item['id'], claimed['lease_token'])
        folder.mkdir(parents=True)
        for name in queue.ASSETS:
            (folder/name).write_bytes(b'queue-state-machine-fixture')
        return item, claimed, folder

    def test_preparation_roundtrip_preserves_continuous_script_and_selected_target(self):
        original = ' '.join(f'Part {i} keeps every word in this complete script.' for i in range(100))
        for target in (1, 17, 239, 240, None):
            with self.subTest(target=target):
                prepared = projects.prepare_script(self.input(script=original, target_seconds=target, transition='slide'))
                self.assertEqual(prepared['target_seconds'], target)
                self.assertTrue(prepared['warnings'])
                self.assertIn('Heuristic', prepared['warnings'][0])
                self.assertGreater(prepared['estimated_speech_seconds'], 0)
                text = '\n'.join(scene['narration'] for scene in prepared['scenes'])
                self.assertEqual(text.split(), original.split())
                for script in (text, original):
                    saved = projects.validate(self.root, self.uid, self.input(
                        script=script, target_seconds=target, storyboard=prepared['scenes']))
                    self.assertEqual(saved['scenes'], [scene['narration'] for scene in prepared['scenes']])
                    self.assertEqual(saved['target_seconds'], target)
                    self.assertTrue(all(scene['transition']=='slide' for scene in saved['storyboard']))
        too_short = projects.prepare_script(self.input(script=original, target_seconds=1))
        self.assertTrue(any('longer' in warning for warning in too_short['warnings']))
        self.assertEqual(projects.quote(self.root, self.uid, self.input())['target_seconds'], 17)

    def test_storyboard_mapping_never_discards_or_retargets_narration(self):
        legacy = self.input(script='One.\nTwo.\nThree.', transition='zoom', storyboard=[{'visual':'cube3d'}])
        result = projects.validate(self.root, self.uid, legacy)
        self.assertEqual(result['scenes'], ['One.', 'Two.', 'Three.'])
        self.assertEqual(result['storyboard'][0]['visual'], 'cube3d')
        self.assertTrue(all(scene['transition']=='zoom' for scene in result['storyboard']))
        bad = [self.input(storyboard=[{}, {}]),
               self.input(storyboard=[{'narration':'A different sentence.'}]),
               self.input(script='One. Two.', storyboard=[{'narration':'One.'}, {}]),
               self.input(script='word '*100, storyboard=[{'duration':1}])]
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError):
                projects.validate(self.root, self.uid, value)

    def test_invalid_target_requests_never_reserve_credits(self):
        before = self.account()
        for target in (241, 0, True, 17.0, '17', float('nan'), float('inf')):
            with self.subTest(target=target), self.assertRaises(ValueError):
                projects.submit(self.db, self.root, self.uid, self.input(target_seconds=target))
        self.assertEqual(queue.list_jobs(self.db, self.uid), [])
        self.assertEqual(self.account()['reserved'], before['reserved'])
        self.assertEqual(self.account()['balance'], before['balance'])

    def test_forty_scene_quote_matches_reservation_and_no_silent_credit_drop(self):
        script = '\n'.join(f'Scene {i} contains its full narration.' for i in range(40))
        board = [{'visual': 'cube3d' if i < 10 else 'grid'} for i in range(40)]
        value = self.input(script=script, storyboard=board, target_seconds=240)
        quote = projects.quote(self.root, self.uid, value)
        self.assertEqual((quote['scenes'], quote['three_d_scenes'], quote['credits']), (40, 10, 50))
        queued = projects.submit(self.db, self.root, self.uid, value, 'forty-scenes')
        replay = projects.submit(self.db, self.root, self.uid, value, 'forty-scenes')
        self.assertEqual(queued['id'], replay['id'])
        self.assertEqual((queued['target_seconds'], queued['credit_cost'], self.account()['reserved']), (240, 50, 50))
        self.assertEqual(len(queue.claim(self.db, 'forty-scenes-worker')['spec']['scenes']), 40)
        queue.cancel(self.db, self.uid, queued['id'])
        self.assertEqual(self.account()['reserved'], 0)

    def test_queue_direct_callers_cannot_bypass_shared_limits(self):
        base = {'id':uuid.uuid4().hex, 'scenes':['One.'], 'storyboard':[], 'style':'minimal', 'target_seconds':240}
        cases = [dict(base, target_seconds=241), dict(base, target_seconds=True),
                 dict(base, scenes=['One.']*41), dict(base, scenes=['x'*301]),
                 dict(base, storyboard=[{'duration':241}]),
                 dict(base, scenes=['One.', 'Two.'], storyboard=[{'duration':120},{'duration':121}]),
                 dict(base, storyboard=[{'narration':'Changed.'}])]
        for value in cases:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.enqueue_raw(value)
        self.assertEqual(self.account()['reserved'], 0)
        self.assertEqual(queue.list_jobs(self.db, self.uid), [])

    def test_unicode_payload_and_target_are_kept_in_durable_spec(self):
        script = 'বাংলা '*1999
        value = self.input(script=script, target_seconds=239)
        item = projects.submit(self.db, self.root, self.uid, value, 'unicode-script')
        with self.db() as connection:
            raw = connection.execute('SELECT spec FROM render_jobs WHERE id=?',(item['id'],)).fetchone()[0]
        self.assertGreater(len(raw.encode()), 50000)
        stored = json.loads(raw)
        self.assertEqual(' '.join(stored['scenes']).split(), script.split())
        self.assertEqual(stored['target_seconds'], 239)
        with self.assertRaisesRegex(ValueError, 'Idempotency'):
            projects.submit(self.db, self.root, self.uid, dict(value, target_seconds=240), 'unicode-script')
        self.assertEqual(self.account()['reserved'], item['credit_cost'])

    def test_pre_upgrade_request_replay_uses_canonical_content(self):
        value = {'id':uuid.uuid4().hex,'title':'Legacy','style':'minimal','scenes':['One.'],'storyboard':[]}
        item = self.enqueue_raw(value, 'old-request')
        with self.db() as connection:
            connection.execute('UPDATE render_jobs SET spec=?,request_hash=? WHERE id=?',
                               (json.dumps(value), queue._request_hash(value), item['id']))
        replay = self.enqueue_raw(dict(value, id=uuid.uuid4().hex), 'old-request')
        self.assertEqual(replay['id'], item['id'])
        self.assertEqual(self.account()['reserved'], 1)

    def test_complete_persists_timing_fields_and_charges_once(self):
        item, claimed, folder = self.attempt()
        result = {'attempt_dir':str(folder),'actual_durations':[239.0],'duration':239.0,
                  'target_seconds':239,'actual_frames':7170,'fps':30,'narration_seconds':1.25,
                  'timing_mode':'target','container_duration':239.0,'output_resolution':'1080x1920'}
        self.assertTrue(queue.complete(self.db, item['id'], claimed['lease_token'], result, self.root))
        public = queue.get_job(self.db, self.uid, item['id'])
        manifest = json.loads((folder.parent/'project.json').read_text())
        for key in (key for key in queue.TIMING_FIELDS if key in result):
            self.assertEqual(public[key], result[key])
            self.assertEqual(manifest[key], result[key])
        self.assertEqual(public['pacing_mode'], 'exact')
        self.assertEqual(manifest['pacing_mode'], 'exact')
        for key in ('added_hold_seconds', 'unused_target_seconds', 'scene_timing'):
            self.assertNotIn(key, public)
            self.assertNotIn(key, manifest)
        self.assertNotIn('attempt_dir', public)
        self.assertEqual(self.account()['used'], 1)
        self.assertEqual(self.account()['reserved'], 0)
        self.assertFalse(queue.complete(self.db, item['id'], claimed['lease_token'], result, self.root))

    def test_oversized_or_malformed_worker_receipt_never_promotes_or_charges(self):
        item, claimed, folder = self.attempt(target=None)
        valid = {'attempt_dir':str(folder),'actual_durations':[240.0],'duration':240.0,
                 'target_seconds':None,'actual_frames':7200,'fps':30,'narration_seconds':1.0,
                 'timing_mode':'auto','container_duration':240.0}
        changes = [{'duration':241,'actual_durations':[241]}, {'duration':True},
                   {'duration':float('nan')}, {'container_duration':240.1},
                   {'actual_frames':7201}, {'fps':True}, {'target_seconds':239},
                   {'actual_durations':[120.0,120.0]}, {'narration_seconds':241}]
        for change in changes:
            with self.subTest(change=change), self.assertRaises(ValueError):
                queue.complete(self.db, item['id'], claimed['lease_token'], dict(valid, **change), self.root)
            self.assertFalse((folder.parent/'video.mp4').exists())
            self.assertEqual(self.account()['used'], 0)
        self.assertEqual(self.account()['reserved'], 1)
        queue.fail(self.db, item['id'], claimed['lease_token'], 'Invalid timing; credits released')
        self.assertEqual(self.account()['reserved'], 0)

    def test_old_invalid_timing_spec_cannot_be_retried_with_new_holds(self):
        item = projects.submit(self.db, self.root, self.uid, self.input())
        queue.cancel(self.db, self.uid, item['id'])
        with self.db() as connection:
            raw = json.loads(connection.execute('SELECT spec FROM render_jobs WHERE id=?',(item['id'],)).fetchone()[0])
            raw['target_seconds'] = 300
            connection.execute('UPDATE render_jobs SET spec=? WHERE id=?',(json.dumps(raw),item['id']))
        with self.assertRaisesRegex(ValueError, '240'):
            queue.retry(self.db, self.uid, item['id'])
        self.assertEqual(self.account()['reserved'], 0)


class DirectorDurationTests(unittest.TestCase):
    def test_every_supported_integer_has_a_bounded_offline_plan(self):
        with patch('urllib.request.urlopen', side_effect=AssertionError('Offline Director must not use a network')):
            for language, topic in (('en','Creative learning'),('bn','নতুন কিছু শেখা')):
                for duration in range(1,241):
                    with self.subTest(language=language, duration=duration):
                        plan = director.plan({'topic':topic,'language':language,'duration':duration})
                        text = [scene['narration'] for scene in plan['scenes']]
                        self.assertEqual(plan['target_seconds'], duration)
                        self.assertEqual(plan['source'], 'template')
                        self.assertTrue(1 <= len(text) <= 40)
                        self.assertTrue(all(1 <= len(item) <= 300 for item in text))
                        self.assertLessEqual(len(' '.join(text).split()), plan['narration_budget_words'])
                        self.assertLessEqual(plan['estimated_speech_seconds'] + len(text)*0.1, duration)
                        self.assertTrue(all(scene['duration']==0 for scene in plan['scenes']))
                        self.assertIn('Heuristic', plan['warnings'][0])
        short = director.plan({'topic':'Learning','duration':17})
        long = director.plan({'topic':'Learning','duration':240})
        self.assertGreater(len(long['scenes']), len(short['scenes']))
        self.assertGreater(len(' '.join(s['narration'] for s in long['scenes']).split()),
                           5 * len(' '.join(s['narration'] for s in short['scenes']).split()))

    def test_invalid_duration_and_conflicting_aliases_fail_before_ai_request(self):
        with patch('urllib.request.urlopen', side_effect=AssertionError('Invalid target must not reach AI')):
            for duration in (0,241,True,False,'17',17.0,None,float('nan'),float('inf')):
                with self.subTest(duration=duration), self.assertRaises(ValueError):
                    director.plan({'topic':'Learning','duration':duration,'provider':'ai'})
            with self.assertRaises(ValueError):
                director.plan({'topic':'Learning','duration':17,'target_seconds':18})
        self.assertEqual(director.plan({'topic':'Learning','target_seconds':239})['target_seconds'],239)
        self.assertEqual(director.plan({'topic':'Learning'})['target_seconds'],15)

    @staticmethod
    def response(scenes):
        return io.BytesIO(json.dumps({'choices':[{'message':{'content':json.dumps({'scenes':scenes})}}]}).encode())

    def test_ai_request_carries_selected_duration_and_response_keeps_complete_narration(self):
        scenes = [{'narration':'Start with one clear idea.','transition':'fade','visual':'grid'},
                  {'narration':'Try a small step and learn.','transition':'slide','visual':'pulse'}]
        requests = []
        def opener(request, timeout):
            requests.append(json.loads(request.data))
            self.assertEqual(timeout,45)
            return self.response(scenes)
        with patch.dict(os.environ,{'OPENAI_API_KEY':'fixture-key','OPENAI_MODEL':'fixture-model'}), patch('urllib.request.urlopen', side_effect=opener):
            plan = director.plan({'topic':'Learning','duration':17,'provider':'ai'})
        sent = json.loads(requests[0]['messages'][1]['content'])
        self.assertEqual(sent['target_seconds'],17)
        self.assertEqual(sent['scene_count'],2)
        self.assertLess(sent['max_total_words'],17*155/60)
        self.assertEqual([scene['narration'] for scene in plan['scenes']], [scene['narration'] for scene in scenes])
        self.assertEqual(plan['source'],'ai')

    def test_invalid_ai_output_is_rejected_without_truncation_or_extra_requests(self):
        valid = {'narration':'Go','transition':'fade','visual':'orbit'}
        invalid = [[dict(valid,narration='word '*59)], [valid]*3, [dict(valid,narration='x'*301)],
                   [dict(valid,narration='')], [dict(valid,visual='unknown')], [None], 'not scenes']
        with patch.dict(os.environ,{'OPENAI_API_KEY':'fixture-key','OPENAI_MODEL':'fixture-model'}):
            for scenes in invalid:
                with self.subTest(scenes_type=type(scenes).__name__), patch('urllib.request.urlopen', return_value=self.response(scenes)) as opener:
                    with self.assertRaises(ValueError):
                        director.plan({'topic':'Learning','duration':17,'provider':'ai'})
                    self.assertEqual(opener.call_count,1)
            with patch('urllib.request.urlopen', return_value=io.BytesIO(b'X'*(director.MAX_AI_RESPONSE_BYTES+1))):
                with self.assertRaisesRegex(ValueError,'oversized'):
                    director.plan({'topic':'Learning','duration':17,'provider':'ai'})


if __name__ == '__main__':
    unittest.main()
