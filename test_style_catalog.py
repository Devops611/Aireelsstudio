"""Pinned catalog integrity and public selection/render-reference contracts."""
from __future__ import annotations

import builtins
import copy
import hashlib
import io
import json
import socket
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

import style_catalog as catalog


LIBRARY = Path(__file__).resolve().parent / 'style_library'
REVISION = '839fc738a85513fc7bd14fb36076029e3d6ac89f'
SOURCE_PREFIX = ('https://github.com/petergpt/cpp-3d-styles/blob/' + REVISION
                 + '/skills/code-to-video-cpp/library/recipes/')
SUMMARY_KEYS = {'id', 'title', 'family', 'mood', 'signature', 'palette', 'source_url'}
DETAIL_KEYS = SUMMARY_KEYS | {'original_subject', 'construction', 'surface',
                              'lighting', 'movement', 'source_revision'}
REFERENCE_KEYS = {'id', 'title', 'mode', 'source_revision', 'source_url',
                  'palette_applied', 'background', 'foreground',
                  'contrast_adjusted', 'geometry_applied', 'direction_status'}


def contrast_ratio(background, foreground):
    """Independent RGB calculation used to verify the public color output."""
    luminances = []
    for color in (background, foreground):
        rgb = bytes.fromhex(color)
        linear = []
        for channel in rgb:
            srgb = channel / 255
            linear.append(srgb / 12.92 if srgb <= 0.04045
                          else ((srgb + 0.055) / 1.055) ** 2.4)
        luminances.append(0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2])
    lighter, darker = sorted(luminances, reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


class CatalogDataTests(unittest.TestCase):
    def test_exactly_630_original_jsons_with_valid_palettes_and_pinned_bytes(self):
        paths = list((LIBRARY / 'recipes').iterdir())
        self.assertEqual({path.name for path in paths},
                         {f'{number}.json' for number in range(1, 631)})
        self.assertEqual(len(paths), 630)
        digest = hashlib.sha256()
        for number in range(1, 631):
            with self.subTest(number=number):
                filename = f'{number}.json'
                raw = (LIBRARY / 'recipes' / filename).read_bytes()
                digest.update(filename.encode('ascii') + b'\0' + raw + b'\0')
                record = json.loads(raw)
                self.assertIs(type(record['number']), int)
                self.assertEqual(record['number'], number)
                self.assertEqual(len(record['visual']['palette']), 5)
                for color in record['visual']['palette']:
                    self.assertRegex(color, r'^#[A-Fa-f0-9]{6}$')
        self.assertEqual(digest.hexdigest(),
                         '6e96a598173dbd97a4b45baa3200585974d2c851d5e984c36d1fa73408815299')

    def test_original_license_and_provenance_are_shipped(self):
        license_text = (LIBRARY / 'LICENSE').read_text(encoding='utf-8')
        self.assertIn('MIT License', license_text)
        self.assertIn('Copyright (c) 2026 petergpt and contributors', license_text)
        self.assertIn('The above copyright notice and this permission notice', license_text)
        provenance = json.loads((LIBRARY / 'UPSTREAM.json').read_bytes())
        self.assertEqual(provenance['repository'], 'https://github.com/petergpt/cpp-3d-styles')
        self.assertEqual(provenance['revision'], REVISION)
        self.assertEqual(provenance['source_directory'], 'skills/code-to-video-cpp/library/recipes')
        self.assertEqual(provenance['recipe_count'], 630)
        self.assertEqual(provenance['license'], 'MIT')
        self.assertIs(provenance['network_access'], False)
        self.assertIn('C++ source code', provenance['not_included'])

    def test_get_style_exposes_canonical_directions_and_numeric_ids(self):
        first = catalog.get_style(1)
        self.assertEqual(set(first), DETAIL_KEYS)
        self.assertEqual((first['id'], first['title'], first['family'], first['mood']),
                         (1, 'Chased brass marquetry', 'Materials', 'Elegant'))
        self.assertIn('scarlet express', first['original_subject'])
        self.assertTrue(first['construction'].startswith('Stack curved horizontal sections'))
        self.assertTrue(first['surface'].startswith('Combine stretched noise'))
        self.assertTrue(first['lighting'].startswith('Sweep reflection stripes'))
        self.assertTrue(first['movement'].startswith('Start the lateral retreat'))
        self.assertEqual(first['palette'], ['#2D3C34', '#6F5736', '#BF904C', '#B7AA73', '#DA5938'])
        self.assertEqual(first['source_url'], SOURCE_PREFIX + '1.json')
        self.assertEqual(first['source_revision'], REVISION)
        for number in range(1, 631):
            with self.subTest(number=number):
                record = catalog.get_style(number)
                self.assertEqual(set(record), DETAIL_KEYS)
                self.assertEqual(record['id'], number)
                self.assertEqual(record['source_url'], SOURCE_PREFIX + f'{number}.json')
                self.assertEqual(record['source_revision'], REVISION)
                for color in record['palette']:
                    self.assertRegex(color, r'^#[A-F0-9]{6}$')
        self.assertEqual(catalog.get_style(630)['title'], 'Liquid motion graphics')

    def test_lookup_rejects_invalid_ids_without_coercion(self):
        invalid = (0, -1, 631, 10**1000, True, False, 1.0, 630.0, '1', '01',
                   '', None, [], {}, float('nan'), float('inf'))
        for value in invalid:
            with self.subTest(value_type=type(value).__name__), self.assertRaises(ValueError):
                catalog.get_style(value)

    def test_modified_recipe_bytes_fail_closed(self):
        catalog._catalog.cache_clear()
        original = Path.read_bytes

        def modified(path):
            raw = original(path)
            return raw + b'\n' if path == LIBRARY / 'recipes' / '1.json' else raw

        try:
            with patch.object(Path, 'read_bytes', modified):
                with self.assertRaisesRegex(RuntimeError, 'bytes do not match'):
                    catalog.get_style(1)
        finally:
            catalog._catalog.cache_clear()
        self.assertEqual(catalog.get_style(1)['title'], 'Chased brass marquetry')

    def test_cold_load_uses_reads_only_and_then_reuses_the_cache(self):
        catalog._catalog.cache_clear()
        original_builtin_open, original_io_open = builtins.open, io.open

        def guarded(original):
            def read_only(file, mode='r', *args, **kwargs):
                if any(flag in mode for flag in ('w', 'a', 'x', '+')):
                    raise AssertionError('Catalog attempted a file write')
                return original(file, mode, *args, **kwargs)
            return read_only

        with (patch('builtins.open', guarded(original_builtin_open)),
              patch('io.open', guarded(original_io_open)),
              patch.object(socket, 'socket', side_effect=AssertionError('Network call')),
              patch.object(subprocess, 'Popen', side_effect=AssertionError('Process call')),
              patch.object(subprocess, 'run', side_effect=AssertionError('Process call'))):
            self.assertEqual(catalog.search()['catalog_total'], 630)
            self.assertEqual(catalog.get_style(1)['id'], 1)
            self.assertIsNotNone(catalog.scene_reference({'style_recipe_id': 630}, '001122', 'FFFFFF'))
            self.assertTrue(catalog.planning_reference({'style_recipe_id': 630})['review_required'])
        with patch.object(Path, 'read_bytes', side_effect=AssertionError('Unexpected reread')):
            self.assertEqual(catalog.get_style(630)['id'], 630)
            self.assertEqual(catalog.search('metaball animation')['items'][0]['id'], 630)


class CatalogSearchTests(unittest.TestCase):
    def test_default_page_and_complete_stable_pagination(self):
        result = catalog.search()
        self.assertEqual((result['total'], result['catalog_total'], result['page'], result['limit']),
                         (630, 630, 1, 12))
        self.assertTrue(result['has_more'])
        self.assertEqual([item['id'] for item in result['items']], list(range(1, 13)))
        self.assertEqual(result['source_revision'], REVISION)
        ids = []
        for page in range(1, 28):
            chunk = catalog.search(page=page, limit=24)
            self.assertEqual(chunk['page'], page)
            self.assertEqual(chunk['has_more'], page < 27)
            for item in chunk['items']:
                self.assertEqual(set(item), SUMMARY_KEYS)
            ids.extend(item['id'] for item in chunk['items'])
        self.assertEqual(ids, list(range(1, 631)))
        self.assertEqual(catalog.search(page=1000, limit=24)['items'], [])
        self.assertFalse(catalog.search(page=1000, limit=24)['has_more'])
        self.assertEqual(len(catalog.search(limit=1)['items']), 1)

    def test_known_families_and_family_filter(self):
        expected = ['Architecture', 'Atmosphere', 'Cinematography', 'Graphics', 'Materials',
                    'Nature', 'Optics', 'Painting', 'Paper', 'Print', 'Puppetry',
                    'Science', 'Sculpture', 'Surrealism', 'Textile']
        self.assertEqual(catalog.search()['families'], expected)
        materials = catalog.search(family='Materials', limit=24)
        self.assertEqual(materials['total'], 60)
        self.assertEqual(materials['families'], expected)
        self.assertTrue(all(item['family'] == 'Materials' for item in materials['items']))
        exact = catalog.search('Chased brass marquetry', family='Materials')
        self.assertEqual([item['id'] for item in exact['items']], [1])
        self.assertEqual(catalog.search('Chased brass marquetry', family='Graphics')['total'], 0)

    def test_literal_title_tag_and_alias_search_has_no_fake_scores(self):
        exact = catalog.search('  LIQUID   motion graphics  ')
        self.assertEqual(exact['total'], 1)
        self.assertEqual(exact['items'][0]['id'], 630)
        self.assertEqual(catalog.search('metaball animation')['items'][0]['id'], 630)
        tags = catalog.search('gold leaf', limit=24)
        self.assertIn(2, [item['id'] for item in tags['items']])
        self.assertEqual(tags, catalog.search('gold leaf', limit=24))
        for result in (exact, tags, catalog.search('glass')):
            self.assertNotIn('score', result)
            self.assertNotIn('confidence', result)
            for item in result['items']:
                self.assertEqual(set(item), SUMMARY_KEYS)

    def test_bengali_visual_aliases_are_literal_search_only(self):
        for alias, english in (('কাগজ', 'paper'), ('কাচ', 'glass'), ('নিয়ন', 'neon'),
                               ('নিয়ন', 'neon'), ('পানি', 'water'), ('জল', 'water'),
                               ('ধাতু', 'metal'), ('কাঠ', 'wood'), ('সোনা', 'gold')):
            with self.subTest(alias=alias):
                translated = catalog.search(alias, limit=24)
                self.assertGreater(translated['total'], 0)
                self.assertEqual(translated, catalog.search(english, limit=24))
        self.assertEqual(catalog.validate_selection({'narration': 'কাগজ কাচ নিয়ন'}), {})

    def test_empty_unknown_and_expression_looking_queries(self):
        self.assertEqual(catalog.search('   '), catalog.search())
        self.assertEqual(catalog.search('x' * 120)['items'], [])
        for query in ('no-such-style-uniquely-absent', '.*', '(?s).*', 'glass|paper',
                      "' OR 1=1 --", '../../recipes/1.json'):
            with self.subTest(query=query):
                result = catalog.search(query)
                self.assertEqual((result['items'], result['total'], result['has_more']), ([], 0, False))
                self.assertEqual(result['catalog_total'], 630)
                self.assertEqual(result['families'], catalog.search()['families'])

    def test_search_parameters_are_bounded_and_never_coerced(self):
        invalid_queries = (None, True, False, 1, [], {}, 'x' * 121, 'glass\0paper')
        for value in invalid_queries:
            with self.subTest(parameter='query', value_type=type(value).__name__), self.assertRaises(ValueError):
                catalog.search(query=value)
        for value in (None, True, 1, [], {}, 'materials', 'Unknown', ' ', '../Materials'):
            with self.subTest(parameter='family', value_type=type(value).__name__), self.assertRaises(ValueError):
                catalog.search(family=value)
        for name, maximum in (('page', 1000), ('limit', 24)):
            for value in (0, -1, maximum + 1, True, False, 1.0, '1', None, [], {},
                          float('nan'), float('inf'), 10**1000):
                with self.subTest(parameter=name, value_type=type(value).__name__), self.assertRaises(ValueError):
                    catalog.search(**{name: value})


class CatalogSelectionTests(unittest.TestCase):
    def test_selection_is_explicit_and_does_not_inherit_a_default(self):
        self.assertEqual(catalog.validate_selection({'style_recipe_id': 1}),
                         {'style_recipe_id': 1, 'style_recipe_mode': 'reference'})
        self.assertEqual(catalog.validate_selection({'style_recipe_id': 630, 'style_recipe_mode': 'palette'}),
                         {'style_recipe_id': 630, 'style_recipe_mode': 'palette'})
        for scene in ({}, {'style': 'neon'}, {'narration': 'Glass and gold.'},
                      {'style_recipe': {'id': 1, 'mode': 'palette'}}, {'style_recipe_detail': {'id': 1}}):
            with self.subTest(scene=scene):
                self.assertEqual(catalog.validate_selection(scene), {})
                self.assertIsNone(catalog.scene_reference(scene, '101010', 'FFFFFF'))
                self.assertIsNone(catalog.planning_reference(scene))

    def test_invalid_selection_ids_modes_and_containers_are_rejected(self):
        for scene in (None, [], '', 1, True):
            with self.subTest(scene=scene), self.assertRaises(ValueError):
                catalog.validate_selection(scene)
        for value in (None, 0, -1, 631, True, False, '1', 1.0, [], {}):
            with self.subTest(id_type=type(value).__name__), self.assertRaises(ValueError):
                catalog.validate_selection({'style_recipe_id': value})
        for mode in (None, '', True, False, 1, [], {}, 'Reference', 'geometry', 'palette '):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                catalog.validate_selection({'style_recipe_id': 1, 'style_recipe_mode': mode})
        for mode in ('reference', 'palette', None, ''):
            with self.subTest(mode_without_id=mode), self.assertRaises(ValueError):
                catalog.validate_selection({'style_recipe_mode': mode})

    def test_client_detail_cannot_override_canonical_reference(self):
        scene = {'style_recipe_id': 1, 'style_recipe_mode': 'palette',
                 'title': 'Forged title', 'palette': ['#000000', '#000000'],
                 'source_url': 'https://invalid.example/', 'source_revision': 'forged',
                 'geometry_applied': True, 'background': '000000', 'foreground': '000000',
                 'style_recipe_detail': {'id': 630, 'title': 'Forged nested title'}}
        before = copy.deepcopy(scene)
        self.assertEqual(catalog.validate_selection(scene),
                         {'style_recipe_id': 1, 'style_recipe_mode': 'palette'})
        result = catalog.scene_reference(scene, '112233', 'FFFFFF')
        self.assertEqual((result['id'], result['title']), (1, 'Chased brass marquetry'))
        self.assertEqual(result['source_url'], SOURCE_PREFIX + '1.json')
        self.assertEqual(result['source_revision'], REVISION)
        self.assertEqual((result['background'], result['foreground']), ('2D3C34', 'B7AA73'))
        self.assertIs(result['geometry_applied'], False)
        self.assertEqual(scene, before)

    def test_reference_mode_preserves_base_colors_exactly(self):
        for mode_fields in ({}, {'style_recipe_mode': 'reference'}):
            result = catalog.scene_reference({'style_recipe_id': 1, **mode_fields}, 'aAbBcC', 'DdeEfF')
            self.assertEqual(set(result), REFERENCE_KEYS)
            self.assertEqual((result['background'], result['foreground']), ('aAbBcC', 'DdeEfF'))
            self.assertEqual(result['mode'], 'reference')
            self.assertIs(result['palette_applied'], False)
            self.assertIs(result['contrast_adjusted'], False)
            self.assertIs(result['geometry_applied'], False)
            self.assertEqual(result['direction_status'], 'reference_only')

    def test_palette_mode_uses_palette_contrast_or_an_explicit_readability_fallback(self):
        normal = catalog.scene_reference({'style_recipe_id': 1, 'style_recipe_mode': 'palette'},
                                         '112233', 'FFFFFF')
        self.assertEqual((normal['background'], normal['foreground']), ('2D3C34', 'B7AA73'))
        self.assertFalse(normal['contrast_adjusted'])
        fallback = catalog.scene_reference({'style_recipe_id': 247, 'style_recipe_mode': 'palette'},
                                           '112233', 'FFFFFF')
        self.assertEqual((fallback['background'], fallback['foreground']), ('C15E36', '000000'))
        self.assertTrue(fallback['contrast_adjusted'])
        for number in range(1, 631):
            with self.subTest(number=number):
                scene = {'style_recipe_id': number, 'style_recipe_mode': 'palette'}
                result = catalog.scene_reference(scene, '112233', 'FFFFFF')
                palette = [color[1:] for color in catalog.get_style(number)['palette']]
                self.assertEqual(result['background'], palette[0])
                self.assertGreaterEqual(contrast_ratio(result['background'], result['foreground']), 3)
                self.assertTrue(result['palette_applied'])
                self.assertFalse(result['geometry_applied'])
                self.assertEqual(result['direction_status'], 'reference_only')
                best_palette_ratio = max(contrast_ratio(palette[0], color) for color in palette[1:])
                if result['contrast_adjusted']:
                    self.assertLess(best_palette_ratio, 3)
                    self.assertIn(result['foreground'], ('FFFFFF', '000000'))
                    self.assertGreaterEqual(contrast_ratio(result['background'], result['foreground']), 4.5)
                else:
                    self.assertIn(result['foreground'], palette[1:])
                    self.assertEqual(contrast_ratio(result['background'], result['foreground']),
                                     best_palette_ratio)
                self.assertEqual(result, catalog.scene_reference(scene, 'abcdef', '123456'))

    def test_selected_scene_requires_exact_six_digit_base_colors(self):
        for mode in ('reference', 'palette'):
            for invalid in (None, True, 123456, [], {}, '', 'FFF', '#FFFFFF',
                            'FFFFFF\n', 'GGGGGG', '1234567'):
                for background, foreground in ((invalid, 'FFFFFF'), ('000000', invalid)):
                    with self.subTest(mode=mode, color_type=type(invalid).__name__), self.assertRaises(ValueError):
                        catalog.scene_reference({'style_recipe_id': 1, 'style_recipe_mode': mode},
                                                background, foreground)
        self.assertIsNone(catalog.scene_reference({}, None, None))

    def test_planning_reference_requires_review_and_never_rewrites_narration(self):
        scene = {'style_recipe_id': 630, 'style_recipe_mode': 'palette',
                 'narration': 'আমার নিজের কথাগুলো ঠিক রাখুন।', 'original_subject': 'Forged subject'}
        before = copy.deepcopy(scene)
        plan = catalog.planning_reference(scene)
        self.assertEqual(set(plan), DETAIL_KEYS | {'mode', 'review_required', 'geometry_applied'})
        self.assertEqual(plan['mode'], 'palette')
        self.assertIs(plan['review_required'], True)
        self.assertIs(plan['geometry_applied'], False)
        self.assertIn('Two orange drops', plan['original_subject'])
        self.assertNotIn('narration', plan)
        self.assertEqual(scene, before)
        self.assertEqual(catalog.planning_reference({'style_recipe_id': 630})['mode'], 'reference')

    def test_caller_mutation_cannot_corrupt_cached_records_or_other_results(self):
        expected_detail = catalog.get_style(1)
        expected_search = catalog.search(limit=1)
        expected_plan = catalog.planning_reference({'style_recipe_id': 1})
        detail = catalog.get_style(1)
        detail['title'] = 'Changed'
        detail['palette'][0] = '#000000'
        result = catalog.search(limit=1)
        result['items'][0]['palette'].clear()
        result['items'][0]['title'] = 'Changed'
        result['families'].clear()
        result['items'].clear()
        plan = catalog.planning_reference({'style_recipe_id': 1})
        plan['palette'][0] = '#000000'
        plan['source_revision'] = 'Changed'
        ref = catalog.scene_reference({'style_recipe_id': 1}, '112233', 'FFFFFF')
        ref['title'] = 'Changed'
        self.assertEqual(catalog.get_style(1), expected_detail)
        self.assertEqual(catalog.search(limit=1), expected_search)
        self.assertEqual(catalog.planning_reference({'style_recipe_id': 1}), expected_plan)
        self.assertEqual(catalog.scene_reference({'style_recipe_id': 1}, '112233', 'FFFFFF')['title'],
                         expected_detail['title'])


if __name__ == '__main__':
    unittest.main()
