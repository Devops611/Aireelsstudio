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
import re
import socket
import ssl
import urllib.error
import urllib.request
from urllib.parse import urlsplit, urlunsplit

MAX_PROBE_BYTES = 256 * 1024
MAX_CHAT_BYTES = 512 * 1024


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


def _auth_headers(api_key: str) -> dict[str, str]:
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if api_key.strip():
        headers["Authorization"] = "Bearer " + api_key.strip()
    return headers


def auto_detect(raw_url: str, api_key: str = "", *, http_get=_http_get_json) -> dict:
    """Probe a custom URL and auto-identify server kind, protocol, and model IDs."""
    base = _normalize_url(raw_url)
    headers = _auth_headers(api_key)
    lower = base.lower()

    # Strip trailing /chat/completions or /models if user pasted a full endpoint path
    base = re.sub(r"/(chat/completions|models|api/tags|health|generate)$", "", base, flags=re.IGNORECASE)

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

    # 2. Check OpenAI-compatible /models (works with OpenAI, OpenRouter, Groq, vLLM, llama.cpp, Gemini OpenAI-compat)
    candidates = [base + "/models"]
    if not base.endswith("/v1") and "/v1beta" not in lower:
        candidates.append(base + "/v1/models")

    for probe_url in candidates:
        data = http_get(probe_url, headers, timeout=8)
        if not isinstance(data, dict):
            continue
        items = data.get("data")
        if isinstance(items, list) and items:
            models = []
            for item in items[:100]:
                if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"].strip():
                    models.append(item["id"].strip())
            if models:
                resolved_base = probe_url[:-len("/models")]
                return {
                    "kind": "llm",
                    "adapter": "openai",
                    "base_url": resolved_base,
                    "models": models,
                    "selected_model": models[0],
                    "ready": True,
                    "message": f"Auto-detected OpenAI-compatible server with {len(models)} model(s).",
                }
        # Gemini native /models returns {"models": [{"name": "models/gemini-..."}]}
        g_items = data.get("models")
        if isinstance(g_items, list) and g_items and "generativelanguage.googleapis.com" in lower:
            models = []
            for item in g_items[:100]:
                if not isinstance(item, dict):
                    continue
                name = item.get("name", "")
                if isinstance(name, str) and name.strip():
                    models.append(name.removeprefix("models/").strip())
            if models:
                return {
                    "kind": "llm",
                    "adapter": "gemini",
                    "base_url": base,
                    "models": models,
                    "selected_model": models[0],
                    "ready": True,
                    "message": f"Auto-detected Google Gemini API with {len(models)} model(s).",
                }

    # 3. Check Ollama native (/api/tags)
    ollama = http_get(base + "/api/tags", headers, timeout=8)
    if isinstance(ollama, dict) and isinstance(ollama.get("models"), list):
        models = [
            str(m.get("name") or m.get("model")).strip()
            for m in ollama["models"][:100]
            if isinstance(m, dict) and (m.get("name") or m.get("model"))
        ]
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
        "Check that the server is running and accepts public/HTTPS requests (or include an API key)."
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
    '     "captions": "karaoke" | "phrase" | "off",\n'
    '     "music": <boolean>,\n'
    '     "sfx": <boolean>,\n'
    '     "script": "<complete multi-line narration script, one scene per line>",\n'
    '     "wan_prompts": ["<photorealistic cinematic prompt for scene 1>", "<scene 2>", ...]}\n'
    "Only include edits when the user asks to create, edit, rewrite, translate, or change the video. "
    "If the user just asks a question, set edits to null."
)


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
            _auth_headers(api_key),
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
        data = http_post(endpoint, payload, _auth_headers(api_key), timeout=90)
        text = str((data.get("message") or {}).get("content", ""))
        return _extract_json_reply(text)

    # OpenAI-compatible chat completions
    endpoint = base if base.endswith("/chat/completions") else base.rstrip("/") + "/chat/completions"
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": system_content}, *bounded],
    }
    data = http_post(endpoint, payload, _auth_headers(api_key), timeout=90)
    try:
        text = str(data["choices"][0]["message"]["content"])
    except (KeyError, IndexError, TypeError):
        raise ValueError("Model returned an unexpected response format.") from None
    return _extract_json_reply(text)
