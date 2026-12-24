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


_CHAT_SYSTEM_PROMPT = (
    "You are AI Reels Studio's interactive creative director & video editor assistant. "
    "Help the user plan, write, rewrite, shorten, translate (English/Bengali), and edit "
    "their video project through conversation. "
    "ALWAYS respond with a single JSON object containing:\n"
    '  "reply": "<helpful concise message to the user>",\n'
    '  "edits": null OR an object with any subset of:\n'
    '    {"title": "<short title>",\n'
    '     "style": "cinematic" | "minimal" | "neon" | "bold",\n'
    '     "language": "en" | "bn",\n'
    '     "duration": <integer 1-240>,\n'
    '     "script": "<complete multi-line narration script, one scene per line>",\n'
    '     "video_prompt": "<single cinematic visual prompt to send to Wan 2.2 video generator>"}\n'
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
