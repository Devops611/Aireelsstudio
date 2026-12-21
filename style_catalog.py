"""Read-only visual references from the pinned, MIT-licensed style recipe data.

Only the bundled JSON data is read. No upstream renderer, native program,
network request or file write is part of this module. See style_library/LICENSE
and style_library/UPSTREAM.json for the original notice and provenance.

Search is deterministic: every whitespace-separated, case-insensitive literal
term must occur in a recipe's indexed text. Titles, aliases and tags rank ahead
of longer descriptions; ties use numeric IDs. There are no wildcard operators,
semantic model calls or confidence scores. A small Bengali vocabulary maps
কাগজ→paper, কাচ→glass, নিয়ন→neon, পানি/জল→water, ধাতু→metal,
কাঠ→wood and সোনা→gold. These aliases affect search only.

Selections have no inherited default. Reference mode preserves supplied colors.
Palette mode uses the first swatch as background, then the remaining swatch
with the greatest sRGB luminance contrast. If that contrast is below 3:1, it
uses whichever of white or black is more readable and reports the adjustment.
Neither mode applies geometry, movement, materials or lighting instructions.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


CATALOG_TOTAL = 630
SOURCE_REVISION = '839fc738a85513fc7bd14fb36076029e3d6ac89f'
MAX_QUERY_CHARS = 120
MAX_PAGE = 1000
MAX_LIMIT = 24
MIN_ACCENT_CONTRAST = 3.0

_SOURCE_REPOSITORY = 'https://github.com/petergpt/cpp-3d-styles'
_SOURCE_DIRECTORY = 'skills/code-to-video-cpp/library/recipes'
_LIBRARY = Path(__file__).resolve().parent / 'style_library'
# Digest of each numeric filename, NUL, its unmodified bytes, NUL, in ID order.
_RECIPE_BYTES_SHA256 = '6e96a598173dbd97a4b45baa3200585974d2c851d5e984c36d1fa73408815299'
_HEX_COLOR = re.compile(r'[0-9A-Fa-f]{6}')
_PALETTE_COLOR = re.compile(r'#[0-9A-Fa-f]{6}')


def _normalized(text):
    return ' '.join(unicodedata.normalize('NFKC', text).casefold().split())


_BENGALI_ALIASES = {
    _normalized(source): (target,)
    for source, target in (
        ('কাগজ', 'paper'), ('কাচ', 'glass'), ('নিয়ন', 'neon'),
        ('নিয়ন', 'neon'), ('পানি', 'water'), ('জল', 'water'),
        ('ধাতু', 'metal'), ('কাঠ', 'wood'), ('সোনা', 'gold'),
    )
}


@dataclass(frozen=True)
class _Style:
    id: int
    title: str
    family: str
    mood: str
    signature: str
    original_subject: str
    construction: str
    surface: str
    lighting: str
    movement: str
    palette: tuple[str, ...]
    source_url: str
    search_fields: tuple[tuple[int, str], ...]
    normalized_title: str


@dataclass(frozen=True)
class _Catalog:
    records: tuple[_Style, ...]
    families: tuple[str, ...]


def _text(record, name):
    value = record[name]
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'Bundled recipe field {name} must be nonempty text')
    return value


def _strings(value):
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError('Bundled recipe tags and aliases must be lists of text')
    return value


@lru_cache(maxsize=1)
def _catalog():
    """Load once on first use; only frozen records and tuples enter the cache."""
    try:
        provenance = json.loads((_LIBRARY / 'UPSTREAM.json').read_bytes())
        expected_provenance = {
            'repository': _SOURCE_REPOSITORY,
            'revision': SOURCE_REVISION,
            'source_directory': _SOURCE_DIRECTORY,
            'recipe_count': CATALOG_TOTAL,
            'license': 'MIT',
        }
        if any(provenance.get(key) != value for key, value in expected_provenance.items()):
            raise ValueError('Bundled recipe provenance does not match the pinned catalog')
        folder = _LIBRARY / 'recipes'
        expected_names = {f'{number}.json' for number in range(1, CATALOG_TOTAL + 1)}
        if {path.name for path in folder.glob('*.json')} != expected_names:
            raise ValueError('Bundled catalog must contain recipe IDs 1 through 630')
        digest = hashlib.sha256()
        records = []
        for number in range(1, CATALOG_TOTAL + 1):
            filename = f'{number}.json'
            raw = (folder / filename).read_bytes()
            digest.update(filename.encode('ascii') + b'\0' + raw + b'\0')
            source = json.loads(raw)
            if type(source['number']) is not int or source['number'] != number:
                raise ValueError('Bundled recipe ID does not match its filename')
            recipe = source['recipe']
            palette = source['visual']['palette']
            if (not isinstance(palette, list) or len(palette) != 5
                    or not all(isinstance(color, str) and _PALETTE_COLOR.fullmatch(color)
                               for color in palette)):
                raise ValueError('Bundled recipe must have five hexadecimal RGB swatches')
            title = _text(source, 'style')
            family = _text(recipe, 'family')
            mood = _text(recipe, 'mood')
            signature = _text(recipe, 'signature')
            subject = _text(source, 'action')
            construction = _text(recipe, 'form')
            surface = _text(recipe, 'surface')
            lighting = _text(recipe, 'optics')
            movement = _text(recipe, 'timing')
            search_fields = (
                (8, _normalized(title)),
                (6, _normalized(' '.join(_strings(source.get('styleAliases', []))))),
                (5, _normalized(' '.join(_strings(recipe['tags'])))),
                (3, _normalized(' '.join((family, mood, recipe['light'], recipe['movement'],
                                         recipe['camera'], source['collection'],
                                         source['visual']['colour'])))),
                (2, _normalized(' '.join((signature, subject, source['title'],
                                         source['description'], source['mechanism'])))),
                (1, _normalized(' '.join((construction, surface, lighting, movement)))),
            )
            records.append(_Style(
                number, title, family, mood, signature, subject, construction,
                surface, lighting, movement, tuple(color.upper() for color in palette),
                f'{_SOURCE_REPOSITORY}/blob/{SOURCE_REVISION}/{_SOURCE_DIRECTORY}/{filename}',
                search_fields, _normalized(title),
            ))
        if digest.hexdigest() != _RECIPE_BYTES_SHA256:
            raise ValueError('Bundled recipe bytes do not match the pinned catalog')
        return _Catalog(tuple(records), tuple(sorted({record.family for record in records})))
    except (OSError, KeyError, TypeError, AttributeError, ValueError) as exc:
        raise RuntimeError(f'Style catalog could not be loaded: {exc}') from exc


def _validated_id(value):
    if type(value) is not int or not 1 <= value <= CATALOG_TOTAL:
        raise ValueError('Style recipe ID must be an integer from 1 to 630')
    return value


def _summary(record):
    return {
        'id': record.id, 'title': record.title, 'family': record.family,
        'mood': record.mood, 'signature': record.signature,
        'palette': list(record.palette), 'source_url': record.source_url,
    }


def get_style(id: int):
    """Return a fresh canonical detail dictionary for a strict integer ID."""
    recipe_id = _validated_id(id)
    record = _catalog().records[recipe_id - 1]
    return {
        **_summary(record), 'original_subject': record.original_subject,
        'construction': record.construction, 'surface': record.surface,
        'lighting': record.lighting, 'movement': record.movement,
        'source_revision': SOURCE_REVISION,
    }


def search(query='', family='', page=1, limit=12):
    """Search the complete local catalog with bounded literal terms and pages."""
    if not isinstance(query, str) or len(query) > MAX_QUERY_CHARS or '\0' in query:
        raise ValueError('Style search query must be text of at most 120 characters without nulls')
    if not isinstance(family, str):
        raise ValueError('Style family must be a known family or an empty string')
    if type(page) is not int or not 1 <= page <= MAX_PAGE:
        raise ValueError('Style search page must be an integer from 1 to 1000')
    if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
        raise ValueError('Style search limit must be an integer from 1 to 24')
    catalog = _catalog()
    if family and family not in catalog.families:
        raise ValueError('Style family must be a known family or an empty string')
    normalized_query = _normalized(query)
    terms = tuple(dict.fromkeys(normalized_query.split()))
    groups = tuple(_BENGALI_ALIASES.get(term, (term,)) for term in terms)
    ranked = []
    for record in catalog.records:
        if family and record.family != family:
            continue
        weights = [
            max((weight for weight, text in record.search_fields
                 if any(term in text for term in alternatives)), default=0)
            for alternatives in groups
        ]
        if any(weight == 0 for weight in weights):
            continue
        rank = sum(weights)
        if normalized_query and normalized_query == record.normalized_title:
            rank += 100
        elif normalized_query and normalized_query in record.normalized_title:
            rank += 10
        ranked.append((rank, record))
    ranked.sort(key=lambda item: (-item[0], item[1].id))
    offset = (page - 1) * limit
    items = [_summary(record) for _, record in ranked[offset:offset + limit]]
    return {
        'items': items, 'total': len(ranked), 'catalog_total': CATALOG_TOTAL,
        'page': page, 'limit': limit, 'has_more': offset + len(items) < len(ranked),
        'families': list(catalog.families), 'source_revision': SOURCE_REVISION,
    }


def validate_selection(scene: dict):
    """Keep only an explicit recipe ID and mode; never trust submitted detail."""
    if not isinstance(scene, dict):
        raise ValueError('Style recipe selection must belong to a scene object')
    if 'style_recipe_id' not in scene:
        if 'style_recipe_mode' in scene:
            raise ValueError('Style recipe mode requires a style recipe ID')
        return {}
    recipe_id = _validated_id(scene['style_recipe_id'])
    mode = scene.get('style_recipe_mode', 'reference')
    if not isinstance(mode, str) or mode not in ('reference', 'palette'):
        raise ValueError('Style recipe mode must be reference or palette')
    return {'style_recipe_id': recipe_id, 'style_recipe_mode': mode}


def _base_color(color):
    if not isinstance(color, str) or not _HEX_COLOR.fullmatch(color):
        raise ValueError('Scene colors must contain exactly six hexadecimal RGB digits')
    return color


def _luminance(color):
    channels = [int(color[index:index + 2], 16) / 255 for index in (0, 2, 4)]
    linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
              for value in channels]
    return sum(value * weight for value, weight in zip(linear, (0.2126, 0.7152, 0.0722)))


def _contrast(first, second):
    a, b = _luminance(first), _luminance(second)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def scene_reference(scene: dict, base_bg, base_fg):
    """Derive the same canonical color/report values for rendering and review."""
    selection = validate_selection(scene)
    if not selection:
        return None
    background, foreground = _base_color(base_bg), _base_color(base_fg)
    record = _catalog().records[selection['style_recipe_id'] - 1]
    palette_applied = selection['style_recipe_mode'] == 'palette'
    contrast_adjusted = False
    if palette_applied:
        palette = tuple(color[1:] for color in record.palette)
        background = palette[0]
        foreground = max(palette[1:], key=lambda color: _contrast(background, color))
        if _contrast(background, foreground) < MIN_ACCENT_CONTRAST:
            foreground = max(('FFFFFF', '000000'),
                             key=lambda color: _contrast(background, color))
            contrast_adjusted = True
    return {
        'id': record.id, 'title': record.title, 'mode': selection['style_recipe_mode'],
        'source_revision': SOURCE_REVISION, 'source_url': record.source_url,
        'palette_applied': palette_applied, 'background': background,
        'foreground': foreground, 'contrast_adjusted': contrast_adjusted,
        'geometry_applied': False, 'direction_status': 'reference_only',
    }


def planning_reference(scene: dict):
    """Return canonical directions for human review, without changing narration."""
    selection = validate_selection(scene)
    if not selection:
        return None
    return {
        **get_style(selection['style_recipe_id']), 'mode': selection['style_recipe_mode'],
        'review_required': True, 'geometry_applied': False,
    }
