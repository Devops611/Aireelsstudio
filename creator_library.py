"""Senior Content Creator Library: script, scene, look, sound, and caption recipes.

Provides curated, zero-dependency production playbooks in English and Bengali
that integrate directly with AI Reels Studio's Workbench, AI Chatbox, Edge
neural voices, and Wan 2.2 cinematic video prompts.
"""
from __future__ import annotations

SCRIPTS: list[dict] = [
    {
        "id": "viral_hook_en",
        "title": "Viral Curiosity Hook (EN)",
        "language": "en",
        "category": "cinematic_reel",
        "duration": 30,
        "lines": [
            "Most creators spend ten hours editing what AI now finishes in ten minutes.",
            "Here is the exact three-step studio workflow top channels are quietly switching to.",
            "Step one: open with a bold visual contrast inside the first three seconds.",
            "Step two: pair tight spoken lines with neural voice and dynamic camera cuts.",
            "Step three: close with one unforgettable takeaway instead of a weak goodbye.",
            "Save this workflow and test it on your very next video.",
        ],
    },
    {
        "id": "doc_opener_en",
        "title": "Documentary Mystery Opener (EN)",
        "language": "en",
        "category": "documentary",
        "duration": 45,
        "lines": [
            "In 2026, a single laptop can direct a scene that once took an entire film crew.",
            "Behind that shift is a quiet revolution in timing, lighting, and human-like narration.",
            "When the script leads and the visuals breathe, viewers forget they are watching software.",
            "Great storytelling was never about expensive gear—it was always about clarity and emotion.",
            "Now every creator holds the keys to the director's chair.",
        ],
    },
    {
        "id": "product_ad_en",
        "title": "High-Convert Product Ad (EN)",
        "language": "en",
        "category": "product_ad",
        "duration": 25,
        "lines": [
            "Still losing viewers in the first two seconds?",
            "Meet the faster way to script, voice, and render studio-grade reels.",
            "Write one idea, pick a pro look, and export crisp vertical HD in minutes.",
            "No messy timelines. No robotic audio. Just scroll-stopping content.",
            "Launch your next campaign today.",
        ],
    },
    {
        "id": "bangla_viral_bn",
        "title": "Viral AI Explainer (BN)",
        "language": "bn",
        "category": "tech_explainer",
        "duration": 30,
        "lines": [
            "এখন আর ঘণ্টার পর ঘণ্টা এডিটিংয়ের দরকার নেই—একটি আইডিয়া থেকেই তৈরি করুন প্রো ভিডিও।",
            "প্রথম তিন সেকেন্ডে এমন একটি লাইন বলুন যাতে দর্শক স্ক্রল থামিয়ে দেখে।",
            "প্রতিটি সিন ছোট, পরিষ্কার এবং ন্যাচারাল ভয়েসের সাথে মিলিয়ে রাখুন।",
            "সিনেমাটিক ভিজ্যুয়াল, ব্যাকগ্রাউন্ড মিউজিক আর কারাওকে ক্যাপশন ভিডিওকে করে তোলে প্রফেশনাল।",
            "আজই এই ফর্মুলাটি আপনার পরের রিলে ব্যবহার করে দেখুন।",
        ],
    },
    {
        "id": "bangla_story_bn",
        "title": "Cinematic Storytelling (BN)",
        "language": "bn",
        "category": "storytelling",
        "duration": 35,
        "lines": [
            "একটি ভালো গল্প শুরু হয় বড় বাজেট দিয়ে নয়—শুরু হয় একটি শক্তিশালী মুহূর্ত দিয়ে।",
            "যখন দর্শক আপনার কথার ভেতরে নিজের ছবি দেখতে পায়, তখনই তারা শেষ পর্যন্ত থাকে।",
            "আলো, শব্দ আর সঠিক গতি—এই তিনটি মিলে তৈরি হয় সিনেমাটিক অনুভূতি।",
            "আপনার পরের গল্পটি আজই শুরু করুন, কারণ আপনার আইডিয়াই সবচেয়ে বড় শক্তি।",
        ],
    },
]

SCENES: list[dict] = [
    {
        "id": "hero_push",
        "title": "Hero Slow Push-In",
        "transition": "zoom",
        "wan_prompt": "Slow cinematic dolly push-in toward a creator desk bathed in moody rim lighting, shallow depth of field, 35mm lens, photorealistic, 4k",
    },
    {
        "id": "macro_reveal",
        "title": "Macro Texture Reveal",
        "transition": "fade",
        "wan_prompt": "Extreme macro close-up gliding across sleek glass and metallic studio hardware with soft cyan reflections, smooth motion, 4k",
    },
    {
        "id": "aerial_establisher",
        "title": "Golden Hour Aerial",
        "transition": "fade",
        "wan_prompt": "Sweeping aerial drone shot over a misty modern skyline at golden hour, volumetric sunlight, cinematic film grain, 4k",
    },
    {
        "id": "dynamic_broll",
        "title": "Dynamic Neon Studio Cut",
        "transition": "slide",
        "wan_prompt": "Energetic tracking shot inside a dark neon-lit editing suite with glowing vertical film monitors, crisp shadows, smooth camera motion, 4k",
    },
    {
        "id": "closing_hold",
        "title": "Calm Closing Frame",
        "transition": "fade",
        "wan_prompt": "Minimalist architectural studio window at dusk, gentle drifting particles in warm backlight, serene cinematic atmosphere, 4k",
    },
]

LOOKS: list[dict] = [
    {
        "id": "look_cinematic",
        "title": "Obsidian Cinema",
        "style": "cinematic",
        "note": "Deep dark canvas, soft violet/gold highlights, filmic contrast.",
    },
    {
        "id": "look_minimal",
        "title": "Clean Editorial",
        "style": "minimal",
        "note": "Crisp airy layout, high legibility for tutorials & quotes.",
    },
    {
        "id": "look_neon",
        "title": "Cyber Tech Neon",
        "style": "neon",
        "note": "High-energy glow tailored for AI, software & futuristic reels.",
    },
    {
        "id": "look_bold",
        "title": "High-Impact Ad",
        "style": "bold",
        "note": "Punchy headline contrast built for hooks, offers & news briefs.",
    },
]

SOUNDS: list[dict] = [
    {
        "id": "epic_narrator",
        "title": "Deep Cinematic Male (EN)",
        "language": "en",
        "voice_provider": "edge",
        "voice_gender": "male",
        "voice_name": "en-US-AndrewNeural",
        "speed": -5,
        "music": True,
        "sfx": True,
        "note": "Rich documentary cadence with warm music bed and cut SFX.",
    },
    {
        "id": "warm_storyteller",
        "title": "Expressive Storyteller (EN)",
        "language": "en",
        "voice_provider": "edge",
        "voice_gender": "female",
        "voice_name": "en-US-AriaNeural",
        "speed": 0,
        "music": True,
        "sfx": True,
        "note": "Natural emotional inflection for storytelling & creator reels.",
    },
    {
        "id": "fast_viral",
        "title": "Fast Viral Reel (EN)",
        "language": "en",
        "voice_provider": "edge",
        "voice_gender": "male",
        "voice_name": "en-US-GuyNeural",
        "speed": 10,
        "music": True,
        "sfx": True,
        "note": "Brisk high-retention pace for 15–45s vertical reels.",
    },
    {
        "id": "british_doc",
        "title": "British Documentary (EN)",
        "language": "en",
        "voice_provider": "edge",
        "voice_gender": "female",
        "voice_name": "en-GB-SoniaNeural",
        "speed": -5,
        "music": True,
        "sfx": True,
        "note": "Calm, authoritative narrator ideal for long-form explainers.",
    },
    {
        "id": "bangla_pro_female",
        "title": "Bangla Natural Female",
        "language": "bn",
        "voice_provider": "edge",
        "voice_gender": "female",
        "voice_name": "bn-BD-NabanitaNeural",
        "speed": 0,
        "music": True,
        "sfx": True,
        "note": "Clear Bangladeshi Bengali neural narration with soft music.",
    },
    {
        "id": "bangla_pro_male",
        "title": "Bangla Documentary Male",
        "language": "bn",
        "voice_provider": "edge",
        "voice_gender": "male",
        "voice_name": "bn-BD-PradeepNeural",
        "speed": -5,
        "music": True,
        "sfx": True,
        "note": "Deep balanced Bengali male voice for storytelling & explainers.",
    },
]

CAPTIONS: list[dict] = [
    {
        "id": "karaoke_punch",
        "title": "Karaoke Highlight (Retention)",
        "caption_mode": "karaoke",
        "note": "Word-by-word highlight synced to measured voice timestamps.",
    },
    {
        "id": "clean_phrase",
        "title": "Clean Phrase (Documentary)",
        "caption_mode": "phrase",
        "note": "Steady full-phrase subtitles ideal for calm long-form videos.",
    },
    {
        "id": "minimal_off",
        "title": "No Burn-In (Pure Cinema)",
        "caption_mode": "off",
        "note": "Clean full-bleed visuals; export SRT separately.",
    },
]

RECIPES: list[dict] = [
    {
        "id": "viral_cinematic_en",
        "title": "Viral Cinematic Reel (EN)",
        "category": "cinematic_reel",
        "script_id": "viral_hook_en",
        "look_id": "look_cinematic",
        "sound_id": "warm_storyteller",
        "caption_id": "karaoke_punch",
        "scene_ids": ["hero_push", "dynamic_broll", "closing_hold"],
    },
    {
        "id": "deep_documentary_en",
        "title": "Deep Documentary (EN)",
        "category": "documentary",
        "script_id": "doc_opener_en",
        "look_id": "look_cinematic",
        "sound_id": "epic_narrator",
        "caption_id": "clean_phrase",
        "scene_ids": ["aerial_establisher", "hero_push", "closing_hold"],
    },
    {
        "id": "high_convert_ad_en",
        "title": "High-Convert Product Ad (EN)",
        "category": "product_ad",
        "script_id": "product_ad_en",
        "look_id": "look_bold",
        "sound_id": "fast_viral",
        "caption_id": "karaoke_punch",
        "scene_ids": ["macro_reveal", "dynamic_broll", "hero_push"],
    },
    {
        "id": "bangla_explainer_pro",
        "title": "Bangla AI Explainer Pro",
        "category": "tech_explainer",
        "script_id": "bangla_viral_bn",
        "look_id": "look_neon",
        "sound_id": "bangla_pro_female",
        "caption_id": "karaoke_punch",
        "scene_ids": ["dynamic_broll", "macro_reveal", "closing_hold"],
    },
    {
        "id": "bangla_cinema_story",
        "title": "Bangla Cinematic Story",
        "category": "storytelling",
        "script_id": "bangla_story_bn",
        "look_id": "look_cinematic",
        "sound_id": "bangla_pro_male",
        "caption_id": "clean_phrase",
        "scene_ids": ["aerial_establisher", "hero_push", "closing_hold"],
    },
]


def _by_id(items: list[dict], item_id: str) -> dict | None:
    return next((item for item in items if item["id"] == item_id), None)


def resolve_recipe(recipe_id: str) -> dict:
    """Expand a recipe ID into a complete ready-to-apply Studio edits bundle."""
    recipe = _by_id(RECIPES, recipe_id)
    if recipe is None:
        raise ValueError(f"Unknown creator recipe: {recipe_id}")
    script = _by_id(SCRIPTS, recipe["script_id"])
    look = _by_id(LOOKS, recipe["look_id"])
    sound = _by_id(SOUNDS, recipe["sound_id"])
    caption = _by_id(CAPTIONS, recipe["caption_id"])
    scenes = [s for sid in recipe["scene_ids"] if (s := _by_id(SCENES, sid))]
    return {
        "id": recipe["id"],
        "title": recipe["title"],
        "category": recipe["category"],
        "edits": {
            "title": script["title"],
            "script": "\n".join(script["lines"]),
            "language": script["language"],
            "duration": script["duration"],
            "style": look["style"],
            "voice_provider": sound["voice_provider"],
            "voice_gender": sound["voice_gender"],
            "voice_name": sound["voice_name"],
            "speed": sound["speed"],
            "music": sound["music"],
            "sfx": sound["sfx"],
            "captions": caption["caption_mode"],
            "wan_prompts": [s["wan_prompt"] for s in scenes],
        },
        "look": look,
        "sound": sound,
        "caption": caption,
        "scenes": scenes,
    }


def catalog() -> dict:
    """Return the complete senior content creator library."""
    return {
        "recipes": [resolve_recipe(r["id"]) for r in RECIPES],
        "scripts": SCRIPTS,
        "scenes": SCENES,
        "looks": LOOKS,
        "sounds": SOUNDS,
        "captions": CAPTIONS,
    }
