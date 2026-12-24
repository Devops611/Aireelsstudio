"""Auto-detect model endpoints from a custom URL and power Studio AI chat edits.

Supports:
- OpenAI-compatible servers (vLLM, llama.cpp, OpenRouter, Groq, OpenAI, custom tunnels)
- Ollama native servers (``/api/tags``)
- Google Gemini OpenAI-compatible / native endpoints
- Wan 2.2 Video Server (``scripts/wan_video_server.py`` via ``/health`` & ``/generate``)
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import ssl
import urllib.error
import urllib.request
from urllib.parse import urlsplit, urlunsplit

MAX_PROBE_BYTES = 8 * 1024 * 1024
MAX_CHAT_BYTES = 2 * 1024 * 1024


def _normalize_url(raw_url: str) -> str:
    if not isinstance(raw_url, str) or not raw_url.strip():
        raise ValueError("Enter a valid server or API URL.")
    url = raw_url.strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("URL must start with http:// or https://")
    host = parts.hostname.lower()
    # Block cloud metadata endpoints explicitly
    if host in ("169.254.169.254", "metadata.google.internal", "0.0.0.0"):
        raise ValueError("This destination is not allowed.")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
            raise ValueError("This destination is not allowed.")
    except ValueError:
        pass
    clean_path = parts.path.rstrip("/")
    return urlunsplit((parts.scheme, parts.netloc, clean_path, "", ""))


def _http_get_json(url: str, headers: dict[str, str], timeout: int = 8) -> dict | None:
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status >= 400:
                return None
            raw = resp.read(MAX_PROBE_BYTES + 1)
            if len(raw) > MAX_PROBE_BYTES:
                return None
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else None
    except Exception:
        return None


def _http_post_json(url: str, payload: dict, headers: dict[str, str], timeout: int = 90) -> dict:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(MAX_CHAT_BYTES + 1)
            if len(raw) > MAX_CHAT_BYTES:
                raise ValueError("Model response exceeded size limit.")
            return json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read(1024).decode("utf-8", errors="ignore")
        raise ValueError(f"Server returned HTTP {exc.code}: {detail[:200]}") from None
    except Exception as exc:
        raise ValueError(f"Could not reach model endpoint: {exc}") from None


def _resolve_api_key(api_key: str, url: str = "") -> str:
    if isinstance(api_key, str) and api_key.strip():
        return api_key.strip()
    lower = (url or "").lower()
    if "openrouter.ai" in lower:
        return os.getenv("OPENROUTER_API_KEY") or os.getenv("OPENAI_API_KEY") or ""
    if "groq.com" in lower:
        return os.getenv("GROQ_API_KEY") or ""
    if "generativelanguage.googleapis.com" in lower:
        return os.getenv("GEMINI_API_KEY") or ""
    if "api.openai.com" in lower:
        return os.getenv("OPENAI_API_KEY") or ""
    return os.getenv("OPENAI_API_KEY") or os.getenv("OPENROUTER_API_KEY") or os.getenv("LOCAL_MODEL_API_KEY") or ""


def _auth_headers(api_key: str, url: str = "") -> dict[str, str]:
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": "AI-Reels-Studio/2.7",
    }
    if "openrouter.ai" in url.lower():
        headers["HTTP-Referer"] = "https://github.com/Devops611/Aireelsstudio"
        headers["X-Title"] = "AI Reels Studio"
    resolved = _resolve_api_key(api_key, url)
    if resolved:
        headers["Authorization"] = "Bearer " + resolved
    return headers


def _extract_model_ids(data) -> list[str]:
    items = None
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        if isinstance(data.get("data"), list):
            items = data["data"]
        elif isinstance(data.get("models"), list):
            items = data["models"]
    if not items:
        return []
    seen = set()
    models: list[str] = []
    for item in items[:2000]:
        raw_id = None
        if isinstance(item, str):
            raw_id = item
        elif isinstance(item, dict):
            raw_id = item.get("id") or item.get("model") or item.get("name")
        if isinstance(raw_id, str):
            cleaned = raw_id.removeprefix("models/").strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                models.append(cleaned)
    return models[:500]


def auto_detect(raw_url: str, api_key: str = "", *, http_get=_http_get_json) -> dict:
    """Probe a custom URL and auto-identify server kind, protocol, and model IDs."""
    base = _normalize_url(raw_url)
    lower = base.lower()

    # Strip trailing /chat/completions or /models if user pasted a full endpoint path
    base = re.sub(r"/(chat/completions|models|api/tags|health|generate)$", "", base, flags=re.IGNORECASE)
    headers = _auth_headers(api_key, base)

    # 1. Check Wan 2.2 Video Server (/health)
    health = http_get(base + "/health", headers, timeout=6)
    if isinstance(health, dict) and health.get("ok") and health.get("model") and "gpus" in health:
        return {
            "kind": "video",
            "adapter": "wan",
            "base_url": base,
            "models": [str(health["model"])],
            "selected_model": str(health["model"]),
            "ready": bool(health.get("ready")),
            "gpus": int(health.get("gpus") or 0),
            "strategy": str(health.get("strategy") or ""),
            "message": f"Detected Wan 2.2 Video Server: {health['model']}",
        }

    # 2. Check OpenAI-compatible /models (OpenRouter, Kilo Code, OpenCode, Groq, vLLM, llama.cpp, Gemini OpenAI-compat, etc.)
    candidates = [base + "/models"]
    if not base.endswith("/v1") and "/v1beta" not in lower:
        candidates.append(base + "/v1/models")

    for probe_url in candidates:
        data = http_get(probe_url, _auth_headers(api_key, probe_url), timeout=15)
        if data is None:
            continue
        models = _extract_model_ids(data)
        if models:
            resolved_base = probe_url[:-len("/models")]
            if "generativelanguage.googleapis.com" in lower and isinstance(data, dict) and "models" in data and "/openai" not in lower:
                return {
                    "kind": "llm",
                    "adapter": "gemini",
                    "base_url": base,
                    "models": models,
                    "selected_model": models[0],
                    "ready": True,
                    "message": f"Auto-detected Google Gemini API with {len(models)} model(s).",
                }
            return {
                "kind": "llm",
                "adapter": "openai",
                "base_url": resolved_base,
                "models": models,
                "selected_model": models[0],
                "ready": True,
                "message": f"Auto-detected {len(models)} model(s) at {resolved_base}.",
            }

    # 3. Check Ollama native (/api/tags)
    ollama = http_get(base + "/api/tags", headers, timeout=10)
    if isinstance(ollama, dict) and isinstance(ollama.get("models"), list):
        models = _extract_model_ids(ollama)
        if models:
            return {
                "kind": "llm",
                "adapter": "ollama",
                "base_url": base,
                "models": models,
                "selected_model": models[0],
                "ready": True,
                "message": f"Auto-detected Ollama server with {len(models)} model(s).",
            }

    raise ValueError(
        "Could not auto-detect any model at that URL. "
        "You can still enter a Model ID manually below and chat directly."
    )


VIDEO_CATEGORIES: dict[str, dict[str, str]] = {
    "cinematic_reel": {
        "label": "Cinematic Reel",
        "style": "cinematic",
        "guidance": "Open with a bold 3-second visual hook, rhythmic short lines, emotional arc, dramatic camera movement cues, and a crisp closing takeaway.",
    },
    "documentary": {
        "label": "Documentary",
        "style": "cinematic",
        "guidance": "Use authoritative narrative pacing, curiosity-gap opening, factual story beats, contrast/tension, slow push-in camera cues, and thoughtful resolution.",
    },
    "product_ad": {
        "label": "Product Ad / Commercial",
        "style": "bold",
        "guidance": "Use Problem -> Agitate -> Solution -> Social Proof -> Clear CTA structure with punchy short phrases and high-contrast studio product shot cues.",
    },
    "tech_explainer": {
        "label": "Tech & AI Explainer",
        "style": "neon",
        "guidance": "Simplify complex tech into plain metaphors, use numbered beats, keep jargon light, and pair each line with clean futuristic macro/UI visual cues.",
    },
    "storytelling": {
        "label": "Storytelling",
        "style": "cinematic",
        "guidance": "Start in the middle of the action (in media res), build stakes, include a turning point, and finish with a memorable emotional lesson.",
    },
    "tutorial": {
        "label": "Step-by-Step Tutorial",
        "style": "minimal",
        "guidance": "State the end result first, break into numbered actionable steps, keep sentences concise for captions, and end with a quick checklist recap.",
    },
    "news_brief": {
        "label": "News & Updates Brief",
        "style": "bold",
        "guidance": "Lead with the headline fact in line 1, add concise who/what/why context, neutral clear tone, and a brief what-happens-next ending.",
    },
    "podcast_clip": {
        "label": "Podcast / Quote Highlight",
        "style": "minimal",
        "guidance": "Highlight a contrarian insight or memorable quote immediately, expand with one vivid example, and finish with a discussion-starting question.",
    },
}

_CHAT_SYSTEM_PROMPT = (
    "You are AI Reels Studio's Senior Film Director, Video Editor, Voice Director, "
    "and Retention Specialist. Help the user plan, write, rewrite, shorten, translate "
    "(English/Bengali), polish pacing, design camera prompts for Wan 2.2, and configure "
    "render/voice settings through conversation.\n"
    "Craft rules (Senior Content Creator standard):\n"
    "- SCRIPT: Open with a scroll-stopping 3-second hook (curiosity, contrast, or bold claim). Follow Hook -> Core Value/Story -> Proof/Example -> Clear Takeaway/CTA. Keep spoken lines tight (8–18 words).\n"
    "- SCENE: Vary framing & camera motion every scene (establishing aerial, macro reveal, dolly push-in, tracking B-roll, calm closing frame). Specify lighting & lens in wan_prompts.\n"
    "- LOOK: Match visual mood to topic (cinematic for stories/docs, neon for AI/tech, bold for ads/news, minimal for tutorials/quotes).\n"
    "- SOUND: Pick the best neural Edge voice for language & tone, tune speed (-10..+15), and recommend music=true, sfx=true for polished pacing.\n"
    "- CAPTION: Recommend karaoke for high-retention short reels, phrase for calm long-form documentaries, off for pure cinema.\n\n"
    "ALWAYS respond with a single JSON object containing:\n"
    '  "reply": "<helpful concise message to the user>",\n'
    '  "edits": null OR an object with any subset of:\n'
    '    {"title": "<short title>",\n'
    '     "style": "cinematic" | "minimal" | "neon" | "bold",\n'
    '     "language": "en" | "bn",\n'
    '     "duration": <integer 1-240>,\n'
    '     "speed": <integer -30 to 30>,\n'
    '     "voice_provider": "edge" | "offline",\n'
    '     "voice_gender": "female" | "male",\n'
    '     "voice_name": "<optional Edge voice ID such as en-US-AndrewNeural, en-US-AriaNeural, en-GB-SoniaNeural, bn-BD-NabanitaNeural, bn-BD-PradeepNeural>",\n'
    '     "captions": "karaoke" | "plain" | "off",\n'
    '     "aspect_ratio": "9:16" | "16:9" | "21:9" | "1:1" | "4:5",\n'
    '     "music_mood": "cinematic" | "epic" | "upbeat" | "lofi" | "corporate" | "documentary",\n'
    '     "music": <boolean>,\n'
    '     "sfx": <boolean>,\n'
    '     "script": "<complete multi-line narration script, one scene per line>",\n'
    '     "wan_prompts": ["<photorealistic cinematic prompt for scene 1>", "<scene 2>", ...],\n'
    '     "youtube": {"title": "<<=100 chars>", "description": "<SEO description>", "hashtags": "#ai #video", "visibility": "private" | "unlisted" | "public", "schedule_at": "<optional ISO-8601 UTC timestamp e.g. 2026-12-25T14:00:00Z>", "made_for_kids": false, "contains_synthetic_media": true}}\n'
    "Only include edits when the user asks to create, edit, rewrite, translate, or change the video. "
    "If the user just asks a question, set edits to null."
)


def wan_status(raw_url: str, *, http_get=_http_get_json) -> dict:
    """Fetch live health & jobs list from a connected Wan 2.2 video server."""
    base = _normalize_url(raw_url)
    base = re.sub(r"/(chat/completions|models|api/tags|health|generate|jobs)$", "", base, flags=re.IGNORECASE)
    headers = _auth_headers("", base)
    health = http_get(base + "/health", headers, timeout=6) or {}
    # /jobs returns a JSON list; urllib helper handles dict so read directly if needed
    jobs = []
    if http_get is _http_get_json:
        try:
            req = urllib.request.Request(base + "/jobs", headers=headers, method="GET")
            with urllib.request.urlopen(req, timeout=8) as resp:
                raw = resp.read(MAX_PROBE_BYTES + 1)
                parsed = json.loads(raw.decode("utf-8"))
                if isinstance(parsed, list):
                    jobs = parsed[:25]
        except Exception:
            jobs = []
    else:
        parsed = http_get(base + "/jobs", headers, timeout=8)
        if isinstance(parsed, list):
            jobs = parsed[:25]
    return {
        "ok": bool(health.get("ok")),
        "ready": bool(health.get("ready")),
        "model": str(health.get("model") or ""),
        "gpus": int(health.get("gpus") or 0),
        "error": str(health.get("error") or ""),
        "server_url": base,
        "jobs": jobs,
    }


def _extract_json_reply(raw_text: str) -> dict:
    cleaned = raw_text.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*\n([\s\S]+?)\n```", cleaned, re.IGNORECASE)
    if fenced:
        cleaned = fenced.group(1).strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict) and isinstance(parsed.get("reply"), str):
            edits = parsed.get("edits") if isinstance(parsed.get("edits"), dict) else None
            return {"reply": parsed["reply"].strip(), "edits": edits}
    except Exception:
        pass
    return {"reply": cleaned or "Done.", "edits": None}


def system_status(db, uid: str) -> dict:
    """Return real, verifiable readiness status for rendering, AI, and YouTube scheduling."""
    import importlib.util
    import shutil
    import render_queue
    import social

    worker = render_queue.worker_status(db)
    social_rows = social.status(db, uid)
    yt_conn = next((row for row in social_rows if row.get("provider") == "youtube"), {})
    yt_targets = social.targets(db, uid, "youtube")
    live_publish = os.getenv("ENABLE_LIVE_PUBLISH") == "1"
    ffmpeg_ok = bool(shutil.which("ffmpeg"))
    ffprobe_ok = bool(shutil.which("ffprobe"))
    espeak_ok = bool(shutil.which("espeak") or shutil.which("espeak-ng"))
    edge_ok = importlib.util.find_spec("edge_tts") is not None
    env_keys = [
        name for name in ("OPENROUTER_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY")
        if os.getenv(name)
    ]
    return {
        "tools": {
            "ffmpeg": ffmpeg_ok,
            "ffprobe": ffprobe_ok,
            "espeak": espeak_ok,
            "edge_tts": edge_ok,
        },
        "render_worker": worker,
        "render_ready": bool(ffmpeg_ok and ffprobe_ok and (espeak_ok or edge_ok)),
        "youtube": {
            "connected": bool(yt_conn.get("connected")),
            "oauth_configured": bool(yt_conn.get("configured")),
            "channels": [
                {"target_id": t.get("target_id"), "label": t.get("label")}
                for t in yt_targets
            ],
            "live_publish_enabled": live_publish,
            "live_ready": bool(yt_conn.get("connected") and yt_targets and live_publish),
        },
        "llm_env_keys": env_keys,
    }


def _parse_schedule_due(value) -> int:
    import datetime
    import time

    if isinstance(value, (int, float)) and value > 0:
        return int(value)
    if isinstance(value, str) and value.strip():
        raw = value.strip().replace("Z", "+00:00")
        dt = datetime.datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return int(dt.timestamp())
    # Default safe schedule: tomorrow (+24h)
    return int(time.time()) + 86400


def schedule_youtube(db, root, uid: str, actor: str, payload: dict) -> dict:
    """Create a real YouTube schedule job (if connected + live enabled) or save a draft plan."""
    import publishing
    import social

    project_id = str(payload.get("project") or "").strip()
    if not project_id:
        raise ValueError("Render a video first before scheduling to YouTube.")
    yt_meta = payload.get("youtube") if isinstance(payload.get("youtube"), dict) else {}
    metadata = {
        "title": str(yt_meta.get("title") or payload.get("title") or "AI Reels Studio Video").strip()[:100],
        "description": str(yt_meta.get("description") or "").strip()[:4500],
        "hashtags": str(yt_meta.get("hashtags") or "#shorts #ai").strip()[:300],
        "visibility": yt_meta.get("visibility") if yt_meta.get("visibility") in ("private", "unlisted", "public") else "private",
        "made_for_kids": bool(yt_meta.get("made_for_kids", False)),
        "contains_synthetic_media": bool(yt_meta.get("contains_synthetic_media", True)),
    }
    due = _parse_schedule_due(yt_meta.get("schedule_at") or payload.get("due"))
    targets = social.targets(db, uid, "youtube")
    social_rows = social.status(db, uid)
    yt_conn = next((row for row in social_rows if row.get("provider") == "youtube"), {})
    live_enabled = os.getenv("ENABLE_LIVE_PUBLISH") == "1"
    live_ready = bool(yt_conn.get("connected") and targets and live_enabled and payload.get("consent") is True)

    if live_ready:
        chosen_target = payload.get("target_id") or targets[0]["target_id"]
        job_ids = publishing.create(
            db, root, uid,
            {
                "project": project_id,
                "providers": ["youtube"],
                "mode": "schedule",
                "due": due,
                "metadata": {"youtube": metadata},
                "targets": {"youtube": chosen_target},
                "consent": True,
            },
            actor=actor,
        )
        return {
            "job_ids": job_ids,
            "mode": "schedule",
            "due": due,
            "live_ready": True,
            "message": f"Scheduled live upload to YouTube ({targets[0].get('label') or 'connected channel'}).",
        }

    # Honest fallback: save a REAL publish draft so nothing is lost
    reasons = []
    if not yt_conn.get("connected"):
        reasons.append("YouTube account not connected yet (open /social.html)")
    elif not targets:
        reasons.append("No YouTube channel discovered yet (open /social.html)")
    if not live_enabled:
        reasons.append("ENABLE_LIVE_PUBLISH=1 is not set on server")
    if payload.get("consent") is not True:
        reasons.append("explicit consent confirmation needed for live upload")

    job_ids = publishing.create(
        db, root, uid,
        {
            "project": project_id,
            "providers": ["youtube"],
            "mode": "draft",
            "due": due,
            "metadata": {"youtube": metadata},
            "targets": {"youtube": targets[0]["target_id"]} if targets else {},
        },
        actor=actor,
    )
    return {
        "job_ids": job_ids,
        "mode": "draft",
        "due": due,
        "live_ready": False,
        "missing": reasons,
        "message": "Saved YouTube publish DRAFT (not live yet): " + "; ".join(reasons) + ".",
    }


def chat(
    *,
    messages: list[dict],
    context: dict | None = None,
    base_url: str = "",
    model: str = "",
    adapter: str = "openai",
    api_key: str = "",
    http_post=_http_post_json,
) -> dict:
    """Send a chat turn to a connected LLM (or Wan 2.2 video server) and return reply + optional edits."""
    if not isinstance(messages, list) or not messages:
        raise ValueError("Send at least one chat message.")
    last_user = next(
        (str(m.get("content", "")).strip() for m in reversed(messages) if m.get("role") == "user"),
        "",
    )
    if not last_user:
        raise ValueError("Message cannot be empty.")

    base = _normalize_url(base_url) if base_url else ""

    # Direct Wan 2.2 video server chat mode: turn the user's message into a video job!
    if adapter == "wan":
        if not base:
            raise ValueError("Connect a Wan 2.2 video server URL first.")
        job = http_post(
            base + "/generate",
            {"prompt": last_user},
            _auth_headers(api_key, base),
            timeout=30,
        )
        filename = job.get("filename") or job.get("id") or "video"
        return {
            "reply": f"Queued Wan 2.2 video generation: {filename}. Open the Wan server link or check status below to preview & download MP4.",
            "edits": None,
            "video_job": {
                "id": job.get("id", ""),
                "filename": filename,
                "status": job.get("status", "queued"),
                "server_url": base,
            },
        }

    if not base or not model:
        raise ValueError("Connect an AI model URL and select a model first.")

    system_content = _CHAT_SYSTEM_PROMPT
    category_key = str((context or {}).get("category") or "").strip()
    if category_key in VIDEO_CATEGORIES:
        cat = VIDEO_CATEGORIES[category_key]
        system_content += (
            f"\n\nActive specialist category: {cat['label']} (preferred style: {cat['style']}). "
            f"Direction: {cat['guidance']}"
        )
    if context:
        system_content += "\n\nCurrent Studio project state:\n" + json.dumps(context, ensure_ascii=False)[:4000]

    bounded = []
    for m in messages[-12:]:
        role = m.get("role")
        content = str(m.get("content", "")).strip()
        if role in ("user", "assistant") and content:
            bounded.append({"role": role, "content": content[:3000]})

    if adapter == "ollama":
        endpoint = base.rstrip("/") + "/api/chat"
        payload = {
            "model": model,
            "stream": False,
            "messages": [{"role": "system", "content": system_content}, *bounded],
        }
        data = http_post(endpoint, payload, _auth_headers(api_key, endpoint), timeout=90)
        text = str((data.get("message") or {}).get("content", ""))
        return _extract_json_reply(text)

    # OpenAI-compatible chat completions
    endpoint = base if base.endswith("/chat/completions") else base.rstrip("/") + "/chat/completions"
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": system_content}, *bounded],
    }
    data = http_post(endpoint, payload, _auth_headers(api_key, endpoint), timeout=90)
    try:
        text = str(data["choices"][0]["message"]["content"])
    except (KeyError, IndexError, TypeError):
        raise ValueError("Model returned an unexpected response format.") from None
    return _extract_json_reply(text)
