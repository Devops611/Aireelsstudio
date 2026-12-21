"""Bounded, local scene illustrations; this is not an image-generation model.

Authored visual kinds are authoritative. Automatic choices use a small, visible
English/Bengali keyword vocabulary and always require human review. Unsupported
subjects receive neutral typography instead of an unrelated stock illustration.
The compositor draws only vector-like shapes and never fetches external media.
"""
from __future__ import annotations

import math
import re
import subprocess
import tempfile
import unicodedata
from pathlib import Path

from duration_policy import FPS, MAX_VIDEO_SECONDS

VISUAL_KINDS = ('auto', 'idea', 'workflow', 'model', 'voice', 'video',
                'publishing', 'analytics', 'education', 'nature', 'typography')
ART_BOX = (100, 600, 980, 1260)
WIDTH, HEIGHT = 1080, 1920
MAX_HEADLINE_CHARS = 72
cv2 = np = None


def _load_media():
    """Keep API-side storyboard preparation independent of worker packages."""
    global cv2, np
    if cv2 is None or np is None:
        try:
            import cv2 as opencv
            import numpy as numpy_module
        except ImportError:
            raise RuntimeError('Install the declared renderer dependencies before generating scene illustrations') from None
        cv2, np = opencv, numpy_module

# Weights express a preference for a specific subject over a general medium.
# They are not semantic confidence scores. Terms are counted once, not once per
# repetition. Bengali inflections are listed explicitly rather than matching
# arbitrary substrings (for example, বন must not match জীবন).
_TERMS = {
    'model': (6, ('language model', 'local model', 'ai model', 'model', 'models',
                  'inference', 'gpu', 'neural', 'মডেল', 'মডেলের', 'মডেলটি',
                  'জিপিইউ', 'ইনফারেন্স', 'কৃত্রিম বুদ্ধিমত্তা')),
    'voice': (4, ('narration', 'narrator', 'voice', 'voiceover', 'voice-over',
                  'audio', 'microphone', 'speech', 'sound', 'কণ্ঠ', 'কণ্ঠস্বর',
                  'বর্ণনা', 'ভয়েস', 'ভয়েস', 'অডিও', 'মাইক্রোফোন')),
    'workflow': (4, ('workflow', 'connection', 'connect', 'connected', 'pipeline',
                     'steps', 'process', 'automation', 'ধাপ', 'ধাপে', 'ধাপটি',
                     'প্রক্রিয়া', 'প্রক্রিয়া', 'সংযোগ', 'সংযুক্ত', 'কর্মপ্রবাহ')),
    'publishing': (5, ('publishing', 'publish', 'published', 'schedule',
                       'scheduled', 'calendar', 'upload', 'youtube', 'tiktok',
                       'instagram', 'facebook', 'linkedin', 'প্রকাশ',
                       'প্রকাশনা', 'সময়সূচি', 'সময়সূচি', 'ক্যালেন্ডার', 'আপলোড')),
    'analytics': (5, ('analytics', 'metrics', 'metric', 'statistics', 'chart',
                      'engagement', 'dashboard', 'insights', 'বারচিত্র',
                      'বিশ্লেষণ', 'পরিসংখ্যান', 'চার্ট', 'ফলাফল', 'মেট্রিক')),
    'education': (4, ('education', 'learning', 'learn', 'lesson', 'lessons',
                      'teach', 'teaching', 'book', 'books', 'study', 'শিক্ষা',
                      'শেখা', 'শিখুন', 'শিখতে', 'বই', 'বইটি', 'পড়াশোনা',
                      'পড়াশোনা', 'পাঠ', 'পাঠটি')),
    'nature': (5, ('nature', 'leaf', 'leaves', 'plant', 'plants', 'tree', 'trees',
                   'forest', 'garden', 'ecology', 'প্রকৃতি', 'প্রকৃতির', 'পাতা',
                   'পাতার', 'গাছ', 'গাছের', 'বন', 'বনের', 'বাগান', 'বাগানের')),
    'idea': (3, ('idea', 'ideas', 'brainstorm', 'brainstorming', 'inspiration',
                 'creative', 'creativity', 'ধারণা', 'ধারণাটি', 'ভাবনা',
                 'সৃজনশীল', 'সৃজনশীলতা', 'অনুপ্রেরণা')),
    'video': (2, ('video', 'videos', 'reel', 'reels', 'film', 'storyboard',
                  'editing', 'cinema', 'clip', 'clips', 'ভিডিও', 'ভিডিওটি',
                  'ভিডিওর', 'রিল', 'রিলস', 'চলচ্চিত্র', 'স্টোরিবোর্ড')),
}


def _term_pattern(term):
    # Python \w does not include all Bengali combining signs. Include the
    # complete Bengali block at boundaries so terms cannot match half a word.
    term = unicodedata.normalize('NFC', term).casefold()
    word = r'\w\u0980-\u09ff'
    return re.compile(r'(?<![' + word + r'])' +
                      r'\s+'.join(re.escape(piece) for piece in term.split()) +
                      r'(?![' + word + r'])', re.IGNORECASE)


_MATCHERS = {kind: tuple((term, _term_pattern(term)) for term in terms)
             for kind, (_, terms) in _TERMS.items()}


def validate_headline(value):
    """Return a single-line optional headline without changing its meaning."""
    if (not isinstance(value, str) or len(value) > MAX_HEADLINE_CHARS
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise ValueError('Scene headline must be a single line of at most 72 characters')
    return value.strip()


def _headline(text):
    normalized = ' '.join(text.split())
    first = re.split(r'(?<=[.!?।])\s+', normalized, maxsplit=1)[0]
    if len(first) <= MAX_HEADLINE_CHARS:
        return first.rstrip('.!। ') or first
    # An excerpt is transparent; it never paraphrases a claim or removes an
    # initial negation. Complete narration remains in the audio and captions.
    prefix = first[:MAX_HEADLINE_CHARS - 1]
    if ' ' in prefix:
        prefix = prefix.rsplit(' ', 1)[0]
    else:
        while prefix and (unicodedata.combining(prefix[-1])
                          or prefix[-1] in '\u200c\u200d'):
            prefix = prefix[:-1]
    return prefix.rstrip(' ,;:') + '…'


def resolve_visual(text, scene, language='en'):
    """Resolve one bounded illustration and retain why it was chosen.

    Automatic keyword matches are suggestions, never verified semantics. An
    explicit non-auto storyboard kind wins even when the script has no related
    keywords. The input narration and storyboard are never mutated.
    """
    if not isinstance(text, str) or not text.strip() or '\x00' in text:
        raise ValueError('Visual selection requires nonempty narration')
    if not isinstance(scene, dict) or language not in ('en', 'bn'):
        raise ValueError('Visual selection requires a scene object and English or Bengali')
    kind = scene.get('visual_kind', 'auto')
    if not isinstance(kind, str) or kind not in VISUAL_KINDS:
        raise ValueError('Unknown scene illustration kind')
    headline = validate_headline(scene.get('headline', '')) or _headline(text)
    if 'media_asset_id' in scene:
        from studio_media import scene_fields
        scene_fields(scene)
        return {'kind': 'imported_media', 'headline': headline, 'source': 'library',
                'matched_terms': [], 'needs_review': True}
    if kind != 'auto':
        return {'kind': kind, 'headline': headline, 'source': 'storyboard',
                'matched_terms': [], 'needs_review': False}
    if scene.get('visual') in ('cube3d', 'torus3d'):
        return {'kind': scene['visual'], 'headline': headline, 'source': 'legacy3d',
                'matched_terms': [], 'needs_review': True}
    normalized = unicodedata.normalize('NFC', text).casefold()
    candidates = []
    for order, (candidate, (weight, _)) in enumerate(_TERMS.items()):
        found = [(match.start(), term) for term, matcher in _MATCHERS[candidate]
                 if (match := matcher.search(normalized)) is not None]
        if found:
            # Specificity is primary, supporting distinct terms are secondary;
            # generic video mentions cannot overwhelm a model/voice subject.
            score = weight * 100 + min(len(found), 20)
            candidates.append((score, -min(item[0] for item in found), -order,
                               candidate, [term for _, term in sorted(found)]))
    if not candidates:
        return {'kind': 'typography', 'headline': headline, 'source': 'fallback',
                'matched_terms': [], 'needs_review': True}
    _, _, _, chosen, matches = max(candidates)
    return {'kind': chosen, 'headline': headline, 'source': 'keyword',
            'matched_terms': matches, 'needs_review': True}


def _mix(a, b, ratio):
    return tuple(int(round(x * (1 - ratio) + y * ratio)) for x, y in zip(a, b))


def _rgb(value):
    if not isinstance(value, str) or re.fullmatch(r'[0-9a-fA-F]{6}', value) is None:
        raise ValueError('Illustration colors must be six hexadecimal RGB digits')
    return tuple(bytes.fromhex(value)[::-1])


def _palette(bg, fg):
    background, accent = _rgb(bg), _rgb(fg)
    light = sum(background) / 3 > 155
    ink = (42, 36, 30) if light else (249, 246, 242)
    # A supplied near-background accent must not make the central subject
    # invisible. This only adjusts illustration contrast, not project colors.
    if sum(abs(a - b) for a, b in zip(background, accent)) < 100:
        accent = ink
    return dict(bg=background, accent=accent, ink=ink,
                panel=_mix(background, ink, .055),
                fill=_mix(background, accent, .12),
                line=_mix(background, ink, .22),
                muted=_mix(background, ink, .5),
                shadow=_mix(background, (0, 0, 0), .16))


def _round(image, box, color, radius=24, width=-1):
    x1, y1, x2, y2 = box
    radius = min(radius, (x2 - x1) // 2, (y2 - y1) // 2)
    points = []
    for cx, cy, start in ((x2-radius, y1+radius, -90),
                          (x2-radius, y2-radius, 0),
                          (x1+radius, y2-radius, 90),
                          (x1+radius, y1+radius, 180)):
        for angle in np.linspace(start, start+90, 12):
            points.append((round(cx + radius * math.cos(math.radians(angle))),
                           round(cy + radius * math.sin(math.radians(angle)))))
    polygon = np.asarray(points, dtype=np.int32)
    if width < 0:
        cv2.fillPoly(image, [polygon], color, cv2.LINE_AA)
    else:
        cv2.polylines(image, [polygon], True, color, width, cv2.LINE_AA)


def _line(image, points, color, width=6, closed=False):
    cv2.polylines(image, [np.asarray(points, dtype=np.int32)], closed,
                  color, width, cv2.LINE_AA)


def _circle(image, center, radius, color, width=-1):
    cv2.circle(image, tuple(map(int, center)), int(radius), color, width, cv2.LINE_AA)


def _card(image, box, palette, radius=32):
    x1, y1, x2, y2 = box
    _round(image, (x1, y1+12, x2, y2+12), palette['shadow'], radius)
    _round(image, box, palette['panel'], radius)
    _round(image, box, palette['line'], radius, 2)


def _arrow(image, start, end, color, width=5, head=13):
    cv2.line(image, start, end, color, width, cv2.LINE_AA)
    angle = math.atan2(end[1]-start[1], end[0]-start[0])
    wings = [(round(end[0]-head*math.cos(angle-sign*.6)),
              round(end[1]-head*math.sin(angle-sign*.6))) for sign in (-1, 1)]
    _line(image, [wings[0], end, wings[1]], color, width)


def _bezier(a, b, c, d, count=40):
    t = np.linspace(0, 1, count)[:, None]
    return ((1-t)**3*np.asarray(a) + 3*(1-t)**2*t*np.asarray(b) +
            3*(1-t)*t**2*np.asarray(c) + t**3*np.asarray(d)).astype(np.int32)


def _background(palette):
    top = np.asarray(_mix(palette['bg'], palette['ink'], .018), dtype=float)
    bottom = np.asarray(palette['bg'], dtype=float)
    rows = np.linspace(top, bottom, HEIGHT).astype(np.uint8)
    return np.repeat(rows[:, None, :], WIDTH, axis=1)


def _idea(image, p):
    angles = np.linspace(math.radians(135), math.radians(405), 100)
    arc = [(round(540+145*math.cos(a)), round(825+145*math.sin(a))) for a in angles]
    outline = np.asarray(arc + [(602, 993), (478, 993)], dtype=np.int32)
    cv2.fillPoly(image, [outline], p['fill'], cv2.LINE_AA)
    _line(image, outline, p['accent'], 7, True)
    _line(image, [(510, 990), (510, 900), (485, 865), (540, 892),
                  (595, 865), (570, 900), (570, 990)], p['ink'], 6)
    _round(image, (478, 996, 602, 1035), p['accent'], 12)
    _round(image, (488, 1048, 592, 1072), p['accent'], 10)
    _round(image, (510, 1085, 570, 1101), p['accent'], 8)
    for angle in (-150, -105, -60, -15, 180):
        a = math.radians(angle)
        _line(image, [(round(540+184*math.cos(a)), round(825+184*math.sin(a))),
                      (round(540+213*math.cos(a)), round(825+213*math.sin(a)))], p['muted'], 5)


def _workflow(image, p):
    for index, center in enumerate((265, 540, 815)):
        _card(image, (center-110, 756, center+110, 1068), p, 28)
        _round(image, (center-42, 801, center+42, 815), p['accent'], 7)
        if index == 0:
            _round(image, (center-48, 858, center+48, 989), p['fill'], 14)
            _round(image, (center-48, 858, center+48, 989), p['accent'], 14, 4)
            for y, length in ((895, 53), (920, 53), (945, 34)):
                _line(image, [(center-26, y), (center-26+length, y)], p['ink'], 5)
        elif index == 1:
            for dx, cy in ((-36, 890), (0, 943), (36, 908)):
                _line(image, [(center+dx, 864), (center+dx, 987)], p['muted'], 5)
                _round(image, (center+dx-12, cy-12, center+dx+12, cy+12), p['accent'], 6)
        else:
            _circle(image, (center, 925), 59, p['fill'])
            _circle(image, (center, 925), 59, p['accent'], 4)
            _line(image, [(center-28, 925), (center-7, 946), (center+32, 902)], p['ink'], 8)
    for x in (386, 661):
        _arrow(image, (x, 914), (x+33, 914), p['accent'], 4, 11)


def _model(image, p):
    _card(image, (370, 740, 710, 1090), p, 36)
    _round(image, (407, 778, 673, 1052), p['fill'], 24)
    _round(image, (407, 778, 673, 1052), p['accent'], 24, 5)
    for y in range(788, 1050, 52):
        _line(image, [(344, y), (370, y)], p['accent'], 8)
        _line(image, [(710, y), (736, y)], p['accent'], 8)
    for x in range(423, 676, 50):
        _line(image, [(x, 714), (x, 740)], p['accent'], 8)
        _line(image, [(x, 1090), (x, 1116)], p['accent'], 8)
    nodes = ((460, 858), (460, 970), (540, 825), (540, 914),
             (540, 1003), (620, 858), (620, 970))
    for a, b in ((0, 2), (0, 3), (1, 3), (1, 4), (2, 5), (3, 5), (3, 6), (4, 6)):
        _line(image, [nodes[a], nodes[b]], p['muted'], 3)
    for node in nodes:
        _circle(image, node, 13, p['accent'])
        _circle(image, node, 5, p['ink'])
    for box in ((146, 844, 292, 986), (788, 844, 934, 986)):
        _card(image, box, p, 22)
        x1, y1, _, _ = box
        for delta, length in ((37, 72), (70, 52), (103, 64)):
            _round(image, (x1+26, y1+delta, x1+26+length, y1+delta+7), p['muted'], 3)
    _arrow(image, (303, 915), (335, 915), p['accent'], 4, 11)
    _arrow(image, (745, 915), (777, 915), p['accent'], 4, 11)


def _voice(image, p):
    _round(image, (239, 750, 371, 958), p['fill'], 65)
    _round(image, (239, 750, 371, 958), p['accent'], 65, 6)
    for y in (808, 839, 870):
        _line(image, [(276, y), (334, y)], p['muted'], 5)
    cv2.ellipse(image, (305, 920), (102, 92), 0, 0, 180, p['ink'], 6, cv2.LINE_AA)
    _line(image, [(203, 884), (203, 920)], p['ink'], 6)
    _line(image, [(407, 884), (407, 920)], p['ink'], 6)
    _line(image, [(305, 1012), (305, 1080)], p['ink'], 7)
    _round(image, (249, 1080, 361, 1093), p['accent'], 6)
    _round(image, (451, 755, 934, 1090), p['panel'], 32)
    _round(image, (451, 755, 934, 1090), p['line'], 32, 2)


def _video(image, p):
    for index, (x, y, bottom) in enumerate(((158, 772, 1099), (430, 704, 1133), (702, 772, 1099))):
        _card(image, (x, y, x+220, bottom), p, 26)
        _round(image, (x+19, y+37, x+201, bottom-56), p['fill'], 16)
        center = (x+110, (y+37+bottom-56)//2)
        _circle(image, center, 39 if index == 1 else 31, p['accent'], 3)
        triangle = np.asarray(((center[0]-9, center[1]-16),
                               (center[0]-9, center[1]+16),
                               (center[0]+17, center[1])), dtype=np.int32)
        cv2.fillConvexPoly(image, triangle, p['ink'], cv2.LINE_AA)
        _round(image, (x+28, bottom-30, x+163, bottom-24), p['muted'], 3)
        _circle(image, (x+184, bottom-27), 5, p['accent'])
    for x, length in ((240, 145), (399, 190), (603, 237)):
        _round(image, (x, 1170, x+length, 1183), p['accent'], 6)


def _publishing(image, p):
    _card(image, (208, 710, 714, 1171), p, 32)
    _round(image, (209, 711, 713, 814), p['fill'], 30)
    _line(image, [(211, 814), (711, 814)], p['line'], 3)
    for x in (336, 586):
        _round(image, (x-11, 681, x+11, 756), p['accent'], 10)
    for row in range(3):
        for column in range(4):
            x, y = 253+column*107, 851+row*91
            selected = row == 1 and column == 2
            _round(image, (x, y, x+68, y+54), p['accent'] if selected else p['line'], 11)
            if selected:
                _line(image, [(x+16, y+27), (x+29, y+39), (x+51, y+15)], p['bg'], 5)
    # A send arrow and its route explain publishing without using a platform
    # logo or claiming that a real calendar date/post has been scheduled.
    _line(image, [(717, 989), (805, 989), (805, 912)], p['muted'], 5)
    plane = np.asarray(((745, 823), (922, 760), (863, 939), (823, 861)), dtype=np.int32)
    cv2.fillPoly(image, [plane], p['fill'], cv2.LINE_AA)
    _line(image, plane, p['accent'], 5, True)
    _line(image, [(823, 861), (922, 760)], p['accent'], 4)


def _analytics(image, p):
    _card(image, (174, 708, 906, 1181), p, 34)
    _line(image, [(246, 792), (246, 1104), (841, 1104)], p['muted'], 4)
    for x, top, opacity in ((300, 939, .55), (442, 822, .75),
                             (584, 890, .6), (726, 774, 1.0)):
        _round(image, (x, top, x+82, 1100), _mix(p['bg'], p['accent'], opacity), 12)
    # These unlabeled illustrative bars carry no measurements or percentages.
    _round(image, (253, 742, 350, 751), p['muted'], 4)


def _education(image, p):
    left = np.concatenate((_bezier((213, 765), (330, 717), (465, 747), (540, 805)),
                           _bezier((540, 805), (540, 930), (540, 1010), (540, 1141)),
                           _bezier((540, 1141), (433, 1085), (335, 1062), (213, 1106))))
    right = left.copy()
    right[:, 0] = WIDTH-right[:, 0]
    for page in (left, right):
        shadow = page + np.asarray((0, 15))
        cv2.fillPoly(image, [shadow], p['shadow'], cv2.LINE_AA)
        cv2.fillPoly(image, [page], p['fill'], cv2.LINE_AA)
        _line(image, page, p['accent'], 5, True)
    _line(image, [(540, 810), (540, 1140)], p['muted'], 4)
    for shift in (0, 62, 124, 186):
        curve = _bezier((265, 822+shift), (335, 801+shift),
                        (412, 818+shift), (478, 853+shift))
        _line(image, curve, p['muted'], 5)
    for shift in (0, 62, 124):
        curve = _bezier((602, 853+shift), (668, 818+shift),
                        (745, 801+shift), (815, 822+shift))
        _line(image, curve, p['muted'], 5)
    bookmark = np.asarray(((731, 755), (789, 749), (789, 1010),
                            (760, 989), (731, 1010)), dtype=np.int32)
    cv2.fillPoly(image, [bookmark], p['accent'], cv2.LINE_AA)


def _nature(image, p):
    leaf = np.concatenate((_bezier((367, 1102), (275, 837), (502, 664), (794, 704)),
                           _bezier((794, 704), (820, 979), (607, 1189), (367, 1102))))
    cv2.fillPoly(image, [leaf], p['fill'], cv2.LINE_AA)
    _line(image, leaf, p['accent'], 6, True)
    stem = _bezier((316, 1171), (420, 1053), (598, 894), (744, 754))
    _line(image, stem, p['accent'], 7)
    for points in (((402, 1069), (386, 1003), (386, 910)),
                   ((475, 995), (460, 910), (474, 825)),
                   ((553, 921), (552, 847), (574, 762)),
                   ((437, 1035), (534, 1066), (621, 1053)),
                   ((515, 957), (629, 979), (714, 929)),
                   ((597, 882), (687, 887), (752, 838))):
        _line(image, points, p['muted'], 4)


def _typography(image, p):
    _card(image, (179, 723, 901, 1159), p, 38)
    for x in (266, 326):
        _circle(image, (x, 819), 22, p['accent'])
        cv2.ellipse(image, (x-13, 811), (35, 49), 0, 5, 88,
                    p['accent'], 13, cv2.LINE_AA)
    for y, length in ((910, 540), (967, 474), (1024, 350)):
        _round(image, (267, y, 267+length, y+14), p['ink'] if y == 910 else p['muted'], 7)


_DRAWERS = {'idea': _idea, 'workflow': _workflow, 'model': _model,
            'voice': _voice, 'video': _video, 'publishing': _publishing,
            'analytics': _analytics, 'education': _education,
            'nature': _nature, 'typography': _typography}


def _frame(base, kind, p, index, frame_count, amplitude, transition):
    image = base.copy()
    phase = index / max(1, frame_count-1)
    if kind == 'voice':
        # Supplied values are measured per video frame by the narration mixer.
        # Zero input produces a flat baseline; there is no fake speaking motion.
        level = .38 if amplitude is None else amplitude
        for bar in range(29):
            envelope = .3 + .7*math.sin(math.pi*(bar+1)/30)**1.4
            harmonic = .5 + .5*abs(math.sin(bar*1.17 + index*.13))
            height = max(3, round(110*level*envelope*harmonic))
            x = 491+bar*14
            _round(image, (x, 923-height, x+6, 923+height), p['accent'], 3)
    # Only this secondary progress accent changes with the transition setting.
    # The subject, card and eventual headline never fade out or arrive late.
    if transition == 'slide':
        start = 403 + round(phase*178)
        end = start+96
    else:
        width = 200 if transition == 'fade' else round(188+24*math.sin(math.pi*phase))
        start, end = 540-width//2, 540+width//2
    opacity = .55+.25*math.sin(math.pi*phase) if transition == 'fade' else .7
    _round(image, (start, 1237, end, 1243), _mix(p['bg'], p['accent'], opacity), 3)
    return image


def _validate_render(kind, frame_count, bg, fg, transition, amplitudes):
    if kind not in _DRAWERS:
        raise ValueError('Resolve auto to a supported illustration before rendering')
    if type(frame_count) is not int or not 1 <= frame_count <= FPS*MAX_VIDEO_SECONDS:
        raise ValueError('Illustration requires 1–7200 video frames')
    if transition not in ('fade', 'slide', 'zoom'):
        raise ValueError('Unknown illustration accent transition')
    _load_media()
    palette = _palette(bg, fg)
    values = None
    if amplitudes is not None:
        try:
            values = np.asarray(amplitudes, dtype=float)
        except (TypeError, ValueError):
            raise ValueError('Voice amplitudes must contain one finite 0–1 value per frame') from None
        if (values.ndim != 1 or len(values) != frame_count
                or not np.isfinite(values).all() or (values < 0).any() or (values > 1).any()):
            raise ValueError('Voice amplitudes must contain one finite 0–1 value per frame')
    return palette, values


def render_scene_frame(kind, bg, fg, *, frame_index=0, frame_count=30,
                       amplitude=None, transition='fade'):
    """Return a BGR preview frame using the same composition as MP4 export."""
    palette, _ = _validate_render(kind, frame_count, bg, fg, transition, None)
    if type(frame_index) is not int or not 0 <= frame_index < frame_count:
        raise ValueError('Preview frame index must be inside the scene')
    if amplitude is not None and (isinstance(amplitude, bool)
                                  or not isinstance(amplitude, (int, float))
                                  or not math.isfinite(amplitude) or not 0 <= amplitude <= 1):
        raise ValueError('Voice amplitude must be a finite number from 0 to 1')
    base = _background(palette)
    _DRAWERS[kind](base, palette)
    return _frame(base, kind, palette, frame_index, frame_count, amplitude, transition)


def render_scene_base(path, kind, frame_count, bg, fg, *, amplitudes=None, transition='fade'):
    """Write an exact-frame, silent H.264 illustration using local FFmpeg only."""
    palette, values = _validate_render(kind, frame_count, bg, fg, transition, amplitudes)
    destination = Path(path)
    base = _background(palette)
    _DRAWERS[kind](base, palette)
    command = ['ffmpeg', '-nostdin', '-y', '-v', 'error', '-f', 'rawvideo',
               '-pixel_format', 'bgr24', '-video_size', f'{WIDTH}x{HEIGHT}',
               '-framerate', str(FPS), '-i', '-', '-an', '-frames:v', str(frame_count),
               '-r', str(FPS), '-fps_mode', 'cfr', '-c:v', 'libx264', '-threads', '2',
               '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-bf', '0',
               '-g', str(FPS*2), '-keyint_min', str(FPS*2), '-sc_threshold', '0',
               '-flags', '+cgop', '-x264-params', 'open-gop=0',
               '-video_track_timescale', '30000', '-movflags', '+faststart', str(destination)]
    # A file-backed stderr avoids pipe deadlocks and does not expose raw paths
    # or command output in a user-facing exception.
    with tempfile.TemporaryFile() as error_log:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=error_log)
        try:
            for index in range(frame_count):
                frame = _frame(base, kind, palette, index, frame_count,
                               None if values is None else float(values[index]), transition)
                process.stdin.write(frame.tobytes())
            process.stdin.close()
            if process.wait(timeout=30):
                raise RuntimeError('Scene illustration encoding failed')
        except BaseException as error:
            if process.poll() is None:
                process.kill()
                process.wait()
            if process.stdin and not process.stdin.closed:
                process.stdin.close()
            destination.unlink(missing_ok=True)
            if not isinstance(error, Exception):
                raise
            raise RuntimeError('Scene illustration encoding failed') from None
    return destination
