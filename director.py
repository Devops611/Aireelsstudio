"""Duration-aware planning for one video; templates work without a network."""
from __future__ import annotations

import json
import math
import os
import re
import urllib.request

from duration_policy import (
    ESTIMATED_WORDS_PER_MINUTE, FPS, MAX_SCENES, MAX_SCENE_CHARS,
    estimate_speech_seconds, fit_report, speech_units, validate_pacing_mode,
    validate_scenes, validate_speed, validate_target,
)
from visual_composer import VISUAL_KINDS, validate_headline

STYLES = ['cinematic', 'minimal', 'neon', 'bold']
TRANS = ['fade', 'slide', 'zoom']
VISUALS = ['orbit', 'grid', 'pulse', 'cube3d', 'torus3d']
MAX_AI_RESPONSE_BYTES = 256 * 1024


def _budget(seconds, speed=0, pacing_mode='exact'):
    # A scene about every ten seconds leaves room for complete narration and
    # visual movement. Text budget stays below nominal speech capacity; actual
    # synthesis, not this heuristic, determines whether the final render fits.
    count = min(MAX_SCENES, max(1, math.ceil(seconds / 10)))
    reserve = 0.25 if pacing_mode == 'exact' else 0.7
    words = max(count, math.floor((seconds - count * reserve)
                                 * ESTIMATED_WORDS_PER_MINUTE * (1 + speed / 100) / 60 * 0.75))
    return count, words


def _template(topic, language, count, word_budget, seconds, speed=0, pacing_mode='exact'):
    if language == 'en':
        pairs = [
            (f"Let's explore {topic}.", 'Focus on one useful idea and a small step you can try.'),
            ('Start with one clear question.', 'Name what you want to learn and why it matters.'),
            ('Explain the idea in plain words.', 'A familiar example can make it easier to follow.'),
            ('Take the first step slowly.', 'Show the choice you made and the reason behind it.'),
            ('Use a small example.', 'Keep the same goal in mind as you work through each part.'),
            ('Look closely at what changes.', 'Describe what you can see before you decide what it means.'),
            ('Keep the useful parts in view.', 'A clear note can help you remember what you tried.'),
            ('Compare two possible choices.', 'Ask which one helps with the goal you set at the start.'),
            ('Pause and check your progress.', 'Is the next step clear, or does it need a simpler example?'),
            ('Try one change at a time.', 'That makes it easier to notice what helped and what did not.'),
            ('Leave room for questions.', 'A good question can show you which part needs a closer look.'),
            ('Make the next step practical.', 'Choose something small enough to try with the tools you already have.'),
            ('Notice what feels difficult.', 'Break that part into smaller steps and work through them with care.'),
            ('Check the source of a claim.', 'Keep facts separate from guesses when you explain your idea.'),
            ('Use your own clear example.', 'Show how the idea connects to a situation your audience can picture.'),
            ('Review what you have learned.', 'Keep the main point visible while you add the next detail.'),
            ('Ask what could be improved.', 'Pick one useful change instead of trying to fix every part at once.'),
            ('Try the example once more.', 'Watch for a different result and record what you changed this time.'),
            ('Explain the choice in your own words.', 'If it still sounds unclear, simplify the example and try again.'),
            ('Invite a thoughtful question.', 'Use it to check whether the main idea came across as you intended.'),
            ('Return to the goal you chose.', 'Keep the steps that helped and note what you would change next.'),
            ('Choose one useful next action.', 'Give it a clear starting point so it is easy to try later.'),
            ('Share what you learned with care.', 'Describe what you tried and leave space for a different experience.'),
            ('Bring the main idea together.', 'Try one small step, review what happens, and keep learning as you go.'),
        ]
        compact = ['Start here', 'Explore one idea', 'Keep it simple', 'Go']
        extra = 'Keep it simple.'
    else:
        pairs = [
            (f'{topic} সম্পর্কে একটি সহজ ধারণা দিয়ে শুরু করি।', 'ছোট একটি কাজ বেছে নিয়ে নিজে চেষ্টা করুন।'),
            ('প্রথমে একটি পরিষ্কার প্রশ্ন ঠিক করুন।', 'কী জানতে চান এবং কেন জানতে চান তা ভাবুন।'),
            ('সহজ ভাষায় মূল ধারণাটি বলুন।', 'পরিচিত একটি উদাহরণ বিষয়টি বুঝতে সাহায্য করতে পারে।'),
            ('প্রথম ধাপটি ধীরে শুরু করুন।', 'কোন পথ বেছে নিয়েছেন এবং কেন তা বোঝান।'),
            ('ছোট একটি উদাহরণ ব্যবহার করুন।', 'প্রতিটি ধাপে আপনার মূল লক্ষ্যটি মনে রাখুন।'),
            ('কী বদলাচ্ছে তা ভালো করে দেখুন।', 'সিদ্ধান্ত নেওয়ার আগে যা দেখছেন তা লিখে রাখুন।'),
            ('কাজের বিষয়গুলো সামনে রাখুন।', 'ছোট একটি নোট আপনার চেষ্টা মনে রাখতে সাহায্য করবে।'),
            ('দুটি সম্ভাব্য পথ তুলনা করুন।', 'কোনটি আপনার ঠিক করা লক্ষ্যে পৌঁছাতে সাহায্য করে দেখুন।'),
            ('একটু থেমে অগ্রগতি দেখুন।', 'পরের ধাপটি পরিষ্কার কি না নিজেকে প্রশ্ন করুন।'),
            ('একবারে একটি পরিবর্তন করুন।', 'কোন পরিবর্তন কাজে লাগল তা বুঝতে সুবিধা হবে।'),
            ('প্রশ্ন করার জায়গা রাখুন।', 'ভালো একটি প্রশ্ন বিষয়টি নতুনভাবে ভাবতে সাহায্য করে।'),
            ('পরের ধাপটি ব্যবহারিক করুন।', 'আপনার কাছে যা আছে তা দিয়েই ছোট করে শুরু করুন।'),
            ('কোন অংশ কঠিন লাগছে দেখুন।', 'সেই অংশটিকে ছোট ছোট ধাপে ভাগ করে চেষ্টা করুন।'),
            ('কোনো দাবির উৎস যাচাই করুন।', 'তথ্য ও অনুমান আলাদা করে আপনার কথা বোঝান।'),
            ('নিজের একটি সহজ উদাহরণ দিন।', 'পরিচিত পরিস্থিতির সঙ্গে ধারণাটির যোগসূত্র দেখান।'),
            ('এতক্ষণে যা শিখেছেন তা দেখুন।', 'নতুন তথ্য যোগ করার সময় মূল কথাটি মনে রাখুন।'),
            ('কী উন্নতি করা যায় ভাবুন।', 'সব একসঙ্গে বদলানোর বদলে একটি কাজ বেছে নিন।'),
            ('উদাহরণটি আরেকবার চেষ্টা করুন।', 'এবার কী বদলাল এবং ফল কী হলো লিখে রাখুন।'),
            ('নিজের ভাষায় বিষয়টি বোঝান।', 'অস্পষ্ট লাগলে আরও সহজ একটি উদাহরণ নিয়ে চেষ্টা করুন।'),
            ('ভাবতে সাহায্য করে এমন প্রশ্ন করুন।', 'আপনার মূল কথাটি পরিষ্কার হয়েছে কি না দেখুন।'),
            ('শুরুর লক্ষ্যটির দিকে ফিরে তাকান।', 'কোন ধাপ কাজে লেগেছে এবং কী বদলাবেন তা ভাবুন।'),
            ('পরের একটি কাজ বেছে নিন।', 'পরে সহজে শুরু করতে তার প্রথম ধাপ ঠিক করুন।'),
            ('যা শিখেছেন তা যত্ন করে বলুন।', 'নিজের চেষ্টা বোঝান এবং অন্য অভিজ্ঞতার জায়গা রাখুন।'),
            ('শেষে মূল ধারণাটি একত্র করুন।', 'ছোট করে চেষ্টা করুন, ফল দেখুন এবং শিখতে থাকুন।'),
        ]
        compact = ['এখানে শুরু করুন', 'সহজ করে ভাবুন', 'শুরু করুন', 'চলুন']
        extra = 'সহজ করে ভাবুন।'
    indexes = list(range(count - 1)) + [len(pairs) - 1] if count > 1 else [0]
    allowance = word_budget / count
    scene_frames = seconds * FPS // count
    tail = 0.1 if pacing_mode == 'exact' else 0.55
    scenes = []
    for i, index in enumerate(indexes):
        first, second = pairs[index]
        candidates = [first + ' ' + second, first + ' ' + extra, first, *compact]
        narration = next((text for text in candidates
                          if len(text) <= MAX_SCENE_CHARS and speech_units(text) <= allowance
                          and math.ceil((estimate_speech_seconds([text], speed) + tail) * FPS - 1e-9) <= scene_frames), None)
        if narration is None:
            # A one-second plan still has one complete word, not a clipped
            # fragment of a longer topic or an invented empty scene.
            narration = compact[-1]
        scenes.append({'narration': narration, 'transition': TRANS[i % len(TRANS)],
                       'visual': VISUALS[i % 3], 'duration': 0})
    return scenes


def _ai(topic, language, audience, seconds, count, word_budget, speed=0, pacing_mode='exact', generate=None):
    instruction = (
        'Write one coherent video script. Return JSON with a scenes array. Each '
        'scene has narration, transition (fade, slide, zoom), and visual (orbit, '
        'grid, pulse, cube3d, torus3d). Each narration is 1–300 characters. '
        'Also supply visual_kind for the narrated subject: auto, idea, workflow, '
        'model, voice, video, publishing, analytics, education, nature, or '
        'typography. These are simple local illustrations, not generated photos '
        'or footage. Choose typography for subjects the other illustrations '
        'cannot represent, and use the legacy visual orbit unless abstract 3D '
        'geometry is explicitly appropriate. Supply a headline of at most 72 '
        'characters, using a short phrase from the narration without adding '
        'claims. Keep the complete spoken sentence in narration. '
        'Use no more than scene_count scenes and max_total_words words in total. '
        'The complete narration must fit the requested target_seconds with room '
        'for pauses. Use concise complete sentences and simple words. Do not '
        'replace omitted text with ellipses. Avoid unsupported factual claims.'
    )
    messages = [{'role': 'system', 'content': instruction},
                {'role': 'user', 'content': json.dumps({
                    'topic': topic, 'language': language, 'audience': audience,
                    'target_seconds': seconds, 'scene_count': count,
                    'max_total_words': word_budget, 'speed': speed,
                    'pacing_mode': pacing_mode}, ensure_ascii=False)}]
    if generate is not None:
        # Route/credential selection belongs to the authenticated model service.
        # Its safe errors must survive instead of being converted into a prompt
        # to retry an inference that may have already run.
        content = generate(messages, max_output_tokens=8192)
    else:
        base_url = (os.getenv('OPENAI_BASE_URL') or 'https://api.openai.com/v1').strip().rstrip('/')
        key = os.getenv('OPENAI_API_KEY') or ''
        model = os.getenv('OPENAI_MODEL') or os.getenv('AI_MODEL') or ''
        is_default_openai = base_url.lower() == 'https://api.openai.com/v1'
        if not model or (is_default_openai and not key):
            raise ValueError('Set OPENAI_API_KEY and OPENAI_MODEL on the server')
        endpoint = base_url if base_url.endswith('/chat/completions') else base_url + '/chat/completions'
        headers = {'Content-Type': 'application/json'}
        if key:
            headers['Authorization'] = 'Bearer ' + key
        payload = {'model': model, 'messages': messages}
        # Default OpenAI and most modern APIs support JSON mode; local servers
        # can still comply via the system prompt if response_format is optional.
        if is_default_openai or os.getenv('OPENAI_JSON_MODE', '1') != '0':
            payload['response_format'] = {'type': 'json_object'}
        request = urllib.request.Request(
            endpoint,
            data=json.dumps(payload).encode(),
            headers=headers,
        )
        with urllib.request.urlopen(request, timeout=90) as response:
            body = response.read(MAX_AI_RESPONSE_BYTES + 1)
        try:
            if len(body) > MAX_AI_RESPONSE_BYTES:
                raise ValueError()
            content = json.loads(body)['choices'][0]['message']['content']
        except (ValueError, TypeError, KeyError, IndexError):
            raise ValueError('AI Director returned an invalid or oversized storyboard') from None
    try:
        if not isinstance(content, str) or len(content.encode('utf-8')) > MAX_AI_RESPONSE_BYTES:
            raise ValueError()
        content = content.strip()
        fenced = re.fullmatch(r'```(?:json)?\s*\n([\s\S]+?)\n```', content, re.IGNORECASE)
        if fenced:
            content = fenced[1]
        scenes = json.loads(content, parse_constant=lambda value: (_ for _ in ()).throw(ValueError()))['scenes']
    except (ValueError, TypeError, KeyError, IndexError):
        raise ValueError('AI Director returned an invalid or oversized storyboard; review the model connection before a new request') from None
    if not isinstance(scenes, list) or not 1 <= len(scenes) <= count:
        raise ValueError('AI Director exceeded the requested scene budget; regenerate a shorter plan')
    result = []
    for scene in scenes:
        if (not isinstance(scene, dict) or not isinstance(scene.get('narration'), str)
                or scene.get('transition') not in TRANS or scene.get('visual') not in VISUALS):
            raise ValueError('AI Director returned an invalid scene')
        prepared = {'narration': scene['narration'], 'transition': scene['transition'],
                    'visual': scene['visual'], 'duration': 0}
        # Older text models may omit the new optional fields. Preserve that
        # distinction and the old visual enum instead of changing request
        # identity or inventing a subject the model never selected.
        if 'visual_kind' in scene:
            kind = scene['visual_kind']
            if not isinstance(kind, str) or kind not in VISUAL_KINDS:
                raise ValueError('AI Director returned an invalid illustration kind')
            prepared['visual_kind'] = kind
        if 'headline' in scene:
            prepared['headline'] = validate_headline(scene['headline'])
        result.append(prepared)
    return result


def plan(x, *, generate=None):
    if not isinstance(x, dict):
        raise ValueError('Director input must be a JSON object')
    topic, language, audience = x.get('topic', ''), x.get('language', 'en'), x.get('audience', 'general')
    if (not isinstance(topic, str) or not 1 <= len(topic.strip()) <= 150 or '\x00' in topic
            or language not in ('en', 'bn') or not isinstance(audience, str)
            or not 1 <= len(audience) <= 100 or '\x00' in audience):
        raise ValueError('Choose a topic of 1–150 characters, English or Bengali, and a short audience description')
    topic = topic.strip()
    seconds = validate_target(x.get('target_seconds', x.get('duration', 15)), allow_auto=False)
    if 'duration' in x and 'target_seconds' in x and validate_target(x['duration'], allow_auto=False) != seconds:
        raise ValueError('Director duration and target_seconds must agree')
    pacing_mode = validate_pacing_mode(x.get('pacing_mode', 'exact'),
                                       x.get('target_seconds', x.get('duration')))
    speed = validate_speed(x.get('speed', 0))
    provider = x.get('provider', 'template')
    if provider not in ('template', 'ai', 'connection'):
        raise ValueError('Choose template, ai or connection for the Director provider')
    if provider == 'connection' and not callable(generate):
        raise ValueError('Select an available workspace model connection before generating')
    count, budget = _budget(seconds, speed, pacing_mode)
    scenes = (_ai(topic, language, audience, seconds, count, budget, speed, pacing_mode,
                  generate=generate if provider == 'connection' else None) if provider in ('ai', 'connection')
              else _template(topic, language, count, budget, seconds, speed, pacing_mode))
    texts = validate_scenes([scene['narration'] for scene in scenes])
    if sum(speech_units(text) for text in texts) > budget + 0.000001:
        raise ValueError('Director narration exceeds the duration planning budget; regenerate a shorter plan')
    report = fit_report(texts, [scene['duration'] for scene in scenes], seconds, pacing_mode, speed)
    estimate = report['estimated_speech_seconds']
    if report['status'] == 'likely_overflow':
        raise ValueError('Director narration is too long for this planning estimate at the selected speed and pacing; shorten it or choose a longer duration')
    for scene, text in zip(scenes, texts):
        scene['narration'] = text
    return {'topic': topic, 'language': language, 'audience': audience,
            'target_seconds': seconds, 'pacing_mode': pacing_mode, 'speed': speed,
            'source': provider, 'scenes': scenes, 'fit_report': report,
            'narration_budget_words': budget, 'estimated_speech_seconds': estimate,
            'warnings': ['Heuristic planning budget only: measured voice timing decides whether this script fits. No narration is cut during rendering.']}
