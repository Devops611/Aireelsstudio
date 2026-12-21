"""Heuristic pacing, complete-text preparation and producer contracts."""
import io
import json
import os
import unittest
from unittest.mock import patch

import automation
import director
import duration_policy as policy
import projects


class PacingPolicyTests(unittest.TestCase):
    def test_mode_is_strict_and_natural_needs_an_explicit_integer_limit(self):
        self.assertEqual(policy.validate_pacing_mode(), 'exact')
        self.assertEqual(policy.validate_pacing_mode('exact', None), 'exact')
        for mode in ('exact', 'natural'):
            for target in (1, 17, 239, 240):
                self.assertEqual(policy.validate_pacing_mode(mode, target), mode)
        for mode in (None, True, 0, [], {}, '', 'Natural', 'auto'):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                policy.validate_pacing_mode(mode, 17)
        for target in (None, 0, 241, True, 1.0, '240', float('nan'), float('inf')):
            with self.subTest(target=target), self.assertRaises(ValueError):
                policy.validate_pacing_mode('natural', target)

    def test_exact_and_natural_reports_use_scene_tails_and_frame_arithmetic(self):
        exact = policy.fit_report(['Hello.', 'Next.'], [0, 0], 10)
        natural = policy.fit_report(['Hello.', 'Next.'], [0, 0], 10, 'natural')
        # Both six-character-or-shorter words have the same 0.55s heuristic.
        self.assertEqual(exact['estimated_speech_seconds'], 1.1)
        self.assertEqual(exact['estimated_output_seconds'], 10)
        self.assertEqual(exact['estimated_added_hold_seconds'], 8.9)
        self.assertEqual([row['estimated_output_seconds'] for row in exact['scenes']], [5, 5])
        self.assertEqual(exact['status'], 'substantial_holds')
        self.assertEqual(natural['estimated_required_seconds'], 2.2)
        self.assertEqual(natural['estimated_output_seconds'], 2.2)
        self.assertEqual(natural['estimated_added_hold_seconds'], 1.1)
        self.assertEqual(natural['suggested_target_seconds'], 3)
        self.assertEqual(natural['basis'], 'heuristic')
        for report in (exact, natural):
            for field in ('estimated_speech_seconds', 'estimated_required_seconds',
                          'estimated_output_seconds', 'estimated_added_hold_seconds'):
                self.assertAlmostEqual(sum(row[field] for row in report['scenes']), report[field], places=5)

    def test_minimums_are_combined_per_scene_before_deciding_fit(self):
        result = policy.fit_report(['Hello.', 'Next.'], [4, 0], 10, 'natural')
        self.assertEqual(result['estimated_required_seconds'], 5.1)
        self.assertEqual(result['scenes'][0]['estimated_output_seconds'], 4)
        mixed = projects.prepare_script({'script': 'Hi.\n' + 'clear ideas ' * 9,
            'target_seconds': 15, 'pacing_mode': 'natural',
            'storyboard': [{'duration': 10}, {'duration': 0}]})['fit_report']
        self.assertLess(mixed['estimated_speech_seconds'], 15)
        self.assertGreater(mixed['estimated_required_seconds'], 15)
        self.assertEqual(mixed['status'], 'likely_overflow')
        self.assertGreater(mixed['suggested_target_seconds'], 15)
        self.assertIsNone(mixed['estimated_output_seconds'])
        self.assertIsNone(mixed['estimated_added_hold_seconds'])
        self.assertTrue(all(row['estimated_output_seconds'] is None for row in mixed['scenes']))

    def test_global_overflow_never_suggests_a_clamped_but_insufficient_target(self):
        report = policy.fit_report(['word ' * 59] * 40, [0] * 40, 240, 'natural', -30)
        self.assertGreater(report['estimated_required_seconds'], 240)
        self.assertEqual(report['status'], 'likely_overflow')
        self.assertIsNone(report['suggested_target_seconds'])
        self.assertIsNone(report['estimated_output_seconds'])
        self.assertIsNone(report['estimated_added_hold_seconds'])

    def test_substantial_hold_status_is_strictly_above_25_percent(self):
        equal = policy.fit_report(['word word word word'], [2.2], 3, 'natural', -6)
        below = policy.fit_report(['word word word word'], [2.2], 3, 'natural', -8)
        above = policy.fit_report(['word word word word'], [2.2], 3, 'natural', -4)
        self.assertEqual((equal['estimated_speech_seconds'], equal['estimated_output_seconds'],
                          equal['estimated_added_hold_seconds']), (1.65, 2.2, .55))
        self.assertEqual(equal['status'], 'within_estimate')
        self.assertEqual(below['status'], 'within_estimate')
        self.assertEqual(above['status'], 'substantial_holds')

    def test_one_second_natural_floor_does_not_change_legacy_automatic_rules(self):
        natural = policy.fit_report(['Go'], [0], 240, 'natural')
        automatic = policy.fit_report(['Go'], [0])
        self.assertEqual(natural['estimated_output_seconds'], 1)
        self.assertEqual(natural['estimated_required_seconds'], 1)
        self.assertEqual(natural['suggested_target_seconds'], 1)
        self.assertAlmostEqual(automatic['estimated_output_seconds'], 29 / 30, places=6)
        self.assertIsNone(automatic['target_seconds'])
        self.assertEqual(automatic['pacing_mode'], 'exact')

    def test_strict_minimum_and_speed_inputs_are_checked_without_provider_calls(self):
        with patch('urllib.request.urlopen', side_effect=AssertionError('No provider request')):
            for minimums in ([], [0, 0], None, [True], [-1], [241], ['1'],
                             [float('nan')], [float('inf')]):
                with self.subTest(minimums=minimums), self.assertRaises(ValueError):
                    policy.fit_report(['Words.'], minimums, 17, 'natural')
            for speed in (None, True, '10', -31, 31, 0.5, float('nan'), 10**500):
                with self.subTest(speed=speed), self.assertRaises(ValueError):
                    policy.fit_report(['Words.'], [0], 17, 'natural', speed)
        slow = policy.fit_report(['Keep every complete word in order.'], [0], 17, 'natural', -30)
        fast = policy.fit_report(['Keep every complete word in order.'], [0], 17, 'natural', 30)
        self.assertGreater(slow['estimated_speech_seconds'], fast['estimated_speech_seconds'])
        self.assertGreater(slow['estimated_required_seconds'], fast['estimated_required_seconds'])

    def test_continuous_unicode_script_and_scene_choices_survive_preparation(self):
        script = ' '.join(f'Part {i}: "Keep these words." বাংলা কথাও থাকুক।' for i in range(60))
        with patch('urllib.request.urlopen', side_effect=AssertionError('No provider request')):
            prepared = projects.prepare_script({'script': script, 'target_seconds': 239,
                'pacing_mode': 'natural', 'speed': -10, 'transition': 'zoom'})
            replay = projects.prepare_script({'script': script, 'target_seconds': 239,
                'pacing_mode': 'natural', 'speed': -10, 'storyboard': prepared['scenes']})
        self.assertEqual(' '.join(row['narration'] for row in replay['scenes']).split(), script.split())
        self.assertEqual(replay['fit_report'], prepared['fit_report'])
        self.assertTrue(all(row['transition'] == 'zoom' for row in replay['scenes']))
        self.assertEqual(prepared['estimated_speech_seconds'], prepared['fit_report']['estimated_speech_seconds'])
        self.assertIn('Heuristic', prepared['warnings'][0])


class DirectorPacingTests(unittest.TestCase):
    def test_selected_speed_changes_budget_and_all_supported_modes_return_shared_report(self):
        budgets = []
        for speed in (-30, 0, 30):
            for mode in ('exact', 'natural'):
                for language in ('en', 'bn'):
                    for target in (17, 67, 137, 239, 240):
                        with self.subTest(speed=speed, mode=mode, language=language, target=target):
                            plan = director.plan({'topic': 'Creative habits', 'duration': target,
                                'pacing_mode': mode, 'speed': speed, 'language': language})
                            text = [row['narration'] for row in plan['scenes']]
                            expected = policy.fit_report(text, [row['duration'] for row in plan['scenes']],
                                                         target, mode, speed)
                            self.assertEqual(plan['fit_report'], expected)
                            self.assertEqual(plan['speed'], speed)
                            self.assertLessEqual(expected['estimated_required_seconds'], target)
                            self.assertLessEqual(sum(policy.speech_units(t) for t in text),
                                                 plan['narration_budget_words'])
            budgets.append(director.plan({'topic': 'Learning', 'duration': 67,
                'speed': speed, 'pacing_mode': 'natural'})['narration_budget_words'])
        self.assertLess(budgets[0], budgets[1])
        self.assertLess(budgets[1], budgets[2])

    def test_invalid_controls_fail_before_ai_transport_and_do_not_infer_natural_limit(self):
        invalid = [{'speed': True}, {'speed': '20'}, {'speed': float('nan')},
                   {'pacing_mode': None}, {'pacing_mode': 'auto'},
                   {'duration': 241}, {'pacing_mode': 'natural', 'duration': None}]
        with patch('urllib.request.urlopen', side_effect=AssertionError('No provider request')):
            for change in invalid:
                with self.subTest(change=change), self.assertRaises(ValueError):
                    director.plan({'topic': 'Learning', 'duration': 17, 'provider': 'ai', **change})
            with self.assertRaises(ValueError):
                director.plan({'topic': 'Learning', 'pacing_mode': 'natural', 'provider': 'ai'})
        self.assertEqual(director.plan({'topic': 'Learning'})['target_seconds'], 15)
        # A slow one-word voice plus the natural tail can exceed one second.
        with self.assertRaisesRegex(ValueError, 'selected speed and pacing'):
            director.plan({'topic': 'Learning', 'duration': 1, 'pacing_mode': 'natural', 'speed': -30})

    def test_ai_transport_receives_budget_mode_and_speed_without_altering_response_text(self):
        text = 'Keep every complete word.'
        body = {'choices': [{'message': {'content': json.dumps({'scenes': [
            {'narration': text, 'transition': 'fade', 'visual': 'orbit'}]})}}]}
        captured = []
        def fixture(request, timeout):
            captured.append(json.loads(request.data))
            return io.BytesIO(json.dumps(body).encode())
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'fixture-only', 'OPENAI_MODEL': 'fixture-model'}), \
             patch('urllib.request.urlopen', side_effect=fixture):
            plan = director.plan({'topic': 'Learning', 'duration': 67, 'provider': 'ai',
                                  'pacing_mode': 'natural', 'speed': -30})
        self.assertEqual(plan['scenes'][0]['narration'], text)
        self.assertEqual(len(captured), 1)
        sent = json.loads(captured[0]['messages'][1]['content'])
        self.assertEqual((sent['target_seconds'], sent['pacing_mode'], sent['speed']), (67, 'natural', -30))
        self.assertEqual(sent['max_total_words'], plan['narration_budget_words'])

    def test_batch_preserves_selected_pacing_and_speaking_speed(self):
        for mode in ('exact', 'natural'):
            items = automation.batch({'topic': 'Creative habits', 'duration': 67,
                'pacing_mode': mode, 'speed': -30, 'count': 2, 'provider': 'template'})
            self.assertEqual(len(items), 2)
            for item in items:
                self.assertEqual((item['pacing_mode'], item['speed'], item['target_seconds']), (mode, -30, 67))
                self.assertEqual(item['script'], '\n'.join(row['narration'] for row in item['storyboard']))


if __name__ == '__main__':
    unittest.main()
