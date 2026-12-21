#!/usr/bin/env python3
"""One-connection outbound text-inference worker. No installs or remote commands.

Only Studio's fixed HTTPS address and the operator's fixed loopback runtime are
used. Job data cannot supply a URL, credential, model override, or executable.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import http.client
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import secrets
import socket
import sys
import threading
import time
from urllib.parse import urlsplit

SOURCE_ROOT = Path(__file__).resolve().parents[1]
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))

MAX_BODY_BYTES = 1024 * 1024
MAX_PROMPT_BYTES = 64 * 1024
MAX_TEXT_BYTES = 64 * 1024
SAFE_ID = re.compile(r"[A-Za-z0-9._:-]{1,160}\Z")
SAFE_LEASE = re.compile(r"[A-Za-z0-9._~+/-]{16,512}={0,2}\Z")
JOB_KEYS = {"id", "lease_token", "deadline", "lease_seconds", "model", "messages",
            "max_output_tokens", "json_mode", "token_parameter"}
ERROR_CODES = {"inference_failed", "inference_timeout", "invalid_response",
               "model_mismatch", "worker_stopping"}
ERROR_MESSAGES = {
    "configuration": "Invalid worker configuration; check the documented flags.",
    "credential_missing": "Set the scoped worker token in STUDIO_GPU_TOKEN.",
    "authorization_rejected": "Studio rejected authorization; check token expiry, revocation, and connection settings.",
    "lease_rejected": "Studio rejected this lease; no result was accepted.",
    "request_rejected": "Studio rejected the worker request.",
    "network_error": "The Studio request could not be confirmed.",
    "http_error": "Studio returned a temporary HTTP error.",
    "invalid_response": "The response did not match the bounded worker protocol.",
    "model_mismatch": "The job model differs from the operator-selected local model.",
    "inference_failed": "Local inference failed; it was not retried.",
    "inference_timeout": "The inference deadline expired; local work may already have run.",
    "worker_stopping": "The worker is stopping and will not claim another job.",
    "duplicate_job": "A previously started lease reappeared; inference was not repeated.",
    "completion_uncertain": "Result delivery could not be confirmed; inference was not repeated.",
}


class BridgeError(ValueError):
    def __init__(self, code: str, *, status: int = 0, retryable: bool = False):
        self.code = code if code in ERROR_MESSAGES else "invalid_response"
        self.status = status
        self.retryable = retryable
        super().__init__(ERROR_MESSAGES[self.code])


def _plain(value, limit, *, empty=False):
    return (isinstance(value, str) and (bool(value) or empty) and len(value) <= limit
            and not any(ord(c) < 32 or ord(c) == 127 for c in value))


def endpoint(value: str, *, local_only=False, allow_http_localhost=False):
    """Canonical operator-supplied endpoint. Local means a literal loopback/localhost."""
    if not _plain(value, 2048) or any(c.isspace() for c in value):
        raise BridgeError("configuration")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except (TypeError, ValueError):
        raise BridgeError("configuration") from None
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment or "?" in value or "#" in value or "\\" in value
            or "%" in parsed.netloc or (port is not None and not 1 <= port <= 65535)):
        raise BridgeError("configuration")
    host = parsed.hostname.lower()
    local = host == "localhost"
    try:
        local = local or ipaddress.ip_address(host).is_loopback
    except ValueError:
        pass
    if local_only and not local:
        raise BridgeError("configuration")
    if parsed.scheme == "http" and not (local and (local_only or allow_http_localhost)):
        raise BridgeError("configuration")
    path = parsed.path.rstrip("/")
    if (not re.fullmatch(r"[A-Za-z0-9._~/-]*", path)
            or any(part in {".", ".."} for part in path.split("/")) or "//" in path):
        raise BridgeError("configuration")
    if host == "localhost":
        try:
            from model_providers import _resolve, ModelProviderError
            resolved = _resolve(host, port or (443 if parsed.scheme == "https" else 80),
                                True, time.monotonic() + 2.0)
            if not ipaddress.ip_address(resolved).is_loopback:
                raise BridgeError("configuration")
        except (OSError, ModelProviderError):
            raise BridgeError("configuration") from None
    authority = f"[{host}]" if ":" in host else host
    if port is not None:
        authority += f":{port}"
    origin = f"{parsed.scheme}://{authority}"
    return origin + path, origin


def _json_bytes(value):
    try:
        data = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except (ValueError, TypeError, UnicodeError):
        raise BridgeError("invalid_response") from None
    if len(data) > MAX_BODY_BYTES:
        raise BridgeError("invalid_response")
    return data


@dataclass(frozen=True)
class Settings:
    studio_url: str
    local_base_url: str
    model: str
    adapter: str = "openai"
    worker_id: str = ""
    device: str = "operator-selected local runtime"
    allow_http_localhost: bool = False
    session_seconds: int = 3600
    local_api_key_env: str = "LOCAL_MODEL_API_KEY"

    def checked(self):
        studio, _ = endpoint(self.studio_url, allow_http_localhost=self.allow_http_localhost)
        local, _ = endpoint(self.local_base_url, local_only=True)
        if (self.adapter not in {"openai", "ollama"} or not _plain(self.model, 240)
                or self.model != self.model.strip()
                or not _plain(self.device, 120)
                or not re.fullmatch(r"[A-Za-z0-9._:-]{1,80}", self.worker_id)
                or type(self.session_seconds) is not int or not 10 <= self.session_seconds <= 86400
                or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,79}", self.local_api_key_env)):
            raise BridgeError("configuration")
        local_path = urlsplit(local).path
        # The native provider appends /api/chat to a root URL.
        if self.adapter == "ollama" and local_path != "":
            raise BridgeError("configuration")
        if self.adapter == "openai" and not local_path.endswith("/v1"):
            raise BridgeError("configuration")
        return Settings(studio, local, self.model, self.adapter, self.worker_id, self.device,
                        self.allow_http_localhost, self.session_seconds, self.local_api_key_env)


class StudioClient:
    """Small HTTPS JSON client: no proxy environment, redirect, or inference retry."""
    def __init__(self, settings: Settings, token: str, *, timeout=10.0):
        self.settings = settings.checked()
        if (not isinstance(token, str) or not 16 <= len(token) <= 2048
                or not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", token)):
            raise BridgeError("credential_missing")
        self._token = token
        self.timeout = min(15.0, max(0.2, float(timeout)))
        self.parts = urlsplit(self.settings.studio_url)

    def post(self, route: str, body: dict, *, timeout=None):
        if route not in {"poll", "heartbeat", "complete"}:
            raise BridgeError("configuration")
        encoded = _json_bytes(body)
        budget = self.timeout if timeout is None else min(self.timeout, max(.05, float(timeout)))
        until = time.monotonic() + budget
        host = self.parts.hostname
        # An explicitly approved localhost HTTP rehearsal never resolves to a remote address.
        if self.parts.scheme == "http" and host == "localhost":
            host = "127.0.0.1"
        # Reuse the portable shared transport's bounded DNS and pinned socket
        # classes. Studio is a fixed operator-selected origin, so its private
        # address is permitted; metadata/link-local addresses remain forbidden.
        from model_providers import (_resolve, _remaining, _PinnedHTTPSConnection,
                                     _PinnedHTTPConnection, ModelProviderError)
        port = self.parts.port or (443 if self.parts.scheme == "https" else 80)
        try:
            address = _resolve(host, port, True, until)
            if host == "localhost" and not ipaddress.ip_address(address).is_loopback:
                raise BridgeError("configuration")
            cls = _PinnedHTTPSConnection if self.parts.scheme == "https" else _PinnedHTTPConnection
            connection = cls(host, port, address=address, timeout=_remaining(until))
            connection.deadline = until
        except ModelProviderError as error:
            if error.code in {"metadata_blocked", "destination_blocked", "invalid_configuration"}:
                raise BridgeError("configuration") from None
            raise BridgeError("network_error", retryable=True) from None

        def expire():
            # HTTP/1.0/Connection:close can set connection.sock=None while the
            # response file still owns the actual socket; retain that handle.
            active = getattr(connection, "_opened_socket", None)
            if active is not None:
                try:
                    active.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

        timer = threading.Timer(max(.001, until - time.monotonic()), expire)
        timer.daemon = True
        timer.start()
        try:
            connection.request("POST", self.parts.path + "/api/model-bridge/" + route,
                encoded, {"Authorization": "Bearer " + self._token,
                          "Content-Type": "application/json", "Accept": "application/json",
                          "Content-Length": str(len(encoded)), "User-Agent": "AI-Reels-Studio-GPU-Bridge/2.4"})
            response = connection.getresponse()
            chunks = []
            size = 0
            while True:
                remaining = until - time.monotonic()
                if remaining <= 0:
                    raise BridgeError("network_error", retryable=True)
                sock = connection.sock or getattr(getattr(response.fp, "raw", None), "_sock", None)
                if sock is not None:
                    sock.settimeout(remaining)
                chunk = response.read1(min(65536, MAX_BODY_BYTES + 1 - size))
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
                if size > MAX_BODY_BYTES:
                    raise BridgeError("invalid_response")
            if time.monotonic() >= until:
                raise BridgeError("network_error", retryable=True)
            if response.status in {401, 403}:
                raise BridgeError("authorization_rejected", status=response.status)
            if response.status in {409, 410}:
                raise BridgeError("lease_rejected", status=response.status)
            if response.status in {408, 429, 500, 502, 503, 504}:
                raise BridgeError("http_error", status=response.status, retryable=True)
            if response.status != 200:
                raise BridgeError("request_rejected", status=response.status)
            try:
                result = json.loads(b"".join(chunks).decode("utf-8"),
                                    parse_constant=lambda value: (_ for _ in ()).throw(ValueError()))
            except (ValueError, UnicodeError):
                raise BridgeError("invalid_response") from None
            if not isinstance(result, dict):
                raise BridgeError("invalid_response")
            return result
        except BridgeError:
            raise
        except ModelProviderError:
            raise BridgeError("network_error", retryable=True) from None
        except (OSError, http.client.HTTPException, ValueError):
            # Never expose URLs, credentials, response bodies, or library exception text.
            raise BridgeError("network_error", retryable=True) from None
        finally:
            timer.cancel()
            connection.close()


def validate_job(raw, model: str, *, now=None):
    now = time.time() if now is None else now
    if not isinstance(raw, dict) or set(raw) != JOB_KEYS:
        raise BridgeError("invalid_response")
    if (not isinstance(raw["id"], str) or not SAFE_ID.fullmatch(raw["id"])
            or not isinstance(raw["lease_token"], str) or not SAFE_LEASE.fullmatch(raw["lease_token"])):
        raise BridgeError("invalid_response")
    if raw["model"] != model:
        raise BridgeError("model_mismatch")
    deadline = raw["deadline"]
    if (type(deadline) not in {int, float} or not math.isfinite(deadline)
            or deadline <= now or deadline > now + 130
            or type(raw["lease_seconds"]) is not int or not 3 <= raw["lease_seconds"] <= 120
            or type(raw["max_output_tokens"]) is not int or not 128 <= raw["max_output_tokens"] <= 8192
            or type(raw["json_mode"]) is not bool
            or not isinstance(raw["token_parameter"], str)
            or raw["token_parameter"] not in {"max_tokens", "max_completion_tokens"}):
        raise BridgeError("invalid_response")
    messages = raw["messages"]
    if not isinstance(messages, list) or not 1 <= len(messages) <= 16:
        raise BridgeError("invalid_response")
    for message in messages:
        if (not isinstance(message, dict) or set(message) != {"role", "content"}
                or not isinstance(message["role"], str)
                or message["role"] not in {"system", "user", "assistant"}
                or not isinstance(message["content"], str)
                or not message["content"].strip() or "\x00" in message["content"]
                or len(message["content"]) > MAX_PROMPT_BYTES):
            raise BridgeError("invalid_response")
    _json_bytes(messages)  # Reject invalid Unicode/JSON before any local request.
    if sum(len(message["content"].encode("utf-8")) for message in messages) > MAX_PROMPT_BYTES:
        raise BridgeError("invalid_response")
    return raw.copy()


def provider_generate(settings, job, timeout):
    """Import the portable shared adapter only when inference is explicitly claimed."""
    _, local_origin = endpoint(settings.local_base_url, local_only=True)
    # This is a dedicated worker process. A job cannot extend the approved origins.
    os.environ["MODEL_ALLOWED_ORIGINS"] = local_origin
    from model_providers import generate, validate_config
    config = validate_config({"adapter": settings.adapter, "base_url": settings.local_base_url,
        "model": settings.model, "max_output_tokens": job["max_output_tokens"],
        "timeout_seconds": 120, "json_mode": job["json_mode"],
        "token_parameter": job["token_parameter"]})
    return generate(config, os.environ.get(settings.local_api_key_env, ""), job["messages"],
                    max_output_tokens=job["max_output_tokens"], timeout_seconds=timeout)


class BridgeWorker:
    def __init__(self, settings, client, *, generate_fn=provider_generate, emit=None):
        self.settings = settings.checked()
        self.client = client
        self.generate_fn = generate_fn
        self.emit = emit or (lambda event: print(json.dumps(event), flush=True))
        self.stop = threading.Event()
        self.started = set()
        self.session_end = time.monotonic() + self.settings.session_seconds

    def event(self, name, code=None):
        payload = {"event": name}
        if code:
            payload["code"] = code
            payload["detail"] = ERROR_MESSAGES.get(code, ERROR_MESSAGES["invalid_response"])
        # Caller never supplies provider response, job content, URLs, or tokens here.
        self.emit(payload)

    def metadata(self):
        return {"worker_id": self.settings.worker_id, "model": self.settings.model,
                "adapter": self.settings.adapter, "device": self.settings.device}

    def _complete(self, body, deadline):
        for attempt in range(2):
            remaining = min(deadline - time.time(), self.session_end - time.monotonic())
            if remaining <= 0:
                raise BridgeError("completion_uncertain")
            try:
                result = self.client.post("complete", body, timeout=remaining)
                if result.get("ok") is not True:
                    raise BridgeError("invalid_response")
                return
            except BridgeError as error:
                if not error.retryable or attempt:
                    if error.retryable:
                        raise BridgeError("completion_uncertain") from None
                    raise
                # Exact same body, worker identity, and lease; never repeat inference.
                self.stop.wait(min(.25, max(0, deadline - time.time())))

    def process_job(self, raw):
        try:
            job = validate_job(raw, self.settings.model)
        except BridgeError as error:
            # Return only a fixed error when the lease envelope itself is well formed.
            if (isinstance(raw, dict) and isinstance(raw.get("id"), str)
                    and SAFE_ID.fullmatch(raw["id"]) and isinstance(raw.get("lease_token"), str)
                    and SAFE_LEASE.fullmatch(raw["lease_token"])
                    and type(raw.get("deadline")) in {int, float}
                    and math.isfinite(raw["deadline"]) and time.time() < raw["deadline"] <= time.time() + 130):
                self._complete({"worker_id": self.settings.worker_id, "job_id": raw["id"],
                    "lease_token": raw["lease_token"], "error": error.code if error.code in ERROR_CODES else "invalid_response"}, raw["deadline"])
            raise
        identity = (job["id"], job["lease_token"])
        if identity in self.started or len(self.started) >= 10000:
            raise BridgeError("duplicate_job")
        self.started.add(identity)
        done = threading.Event()
        lease_lost = threading.Event()
        heartbeat_error = []
        body = self.metadata() | {"job_id": job["id"], "lease_token": job["lease_token"]}

        def heartbeat_once():
            remaining = min(job["deadline"] - time.time(), self.session_end - time.monotonic())
            if remaining <= 0 or self.stop.is_set():
                raise BridgeError("worker_stopping" if self.stop.is_set() else "inference_timeout")
            reply = self.client.post("heartbeat", body, timeout=remaining)
            if reply.get("ok") is not True:
                raise BridgeError("lease_rejected")

        heartbeat_once()  # Fresh token/lease check immediately before local inference.

        def heartbeat_loop():
            interval = min(8.0, job["lease_seconds"] / 3)
            while not done.wait(interval):
                try:
                    heartbeat_once()
                except BridgeError as error:
                    heartbeat_error.append(error.code)
                    lease_lost.set()
                    return

        thread = threading.Thread(target=heartbeat_loop, name="studio-gpu-heartbeat", daemon=True)
        thread.start()
        self.event("inference_started")
        error_code = None
        text = None
        try:
            remaining = min(120.0, job["deadline"] - time.time() - .5,
                            self.session_end - time.monotonic() - .5)
            if remaining <= 0:
                raise BridgeError("inference_timeout")
            text = self.generate_fn(self.settings, job, remaining)
            if (not isinstance(text, str) or not text.strip()
                    or len(text.encode("utf-8")) > MAX_TEXT_BYTES):
                error_code = "invalid_response"
        except KeyboardInterrupt:
            self.stop.set()
            error_code = "worker_stopping"
        except Exception as error:
            # The shared provider error's safe code can classify timeouts; no raw text.
            code = getattr(error, "code", "")
            error_code = "inference_timeout" if isinstance(code, str) and "timeout" in code else "inference_failed"
        finally:
            done.set()
            thread.join(timeout=min(self.client.timeout + .25, 16.0))
        if thread.is_alive() or lease_lost.is_set():
            self.event("result_discarded", heartbeat_error[0] if heartbeat_error else "lease_rejected")
            raise BridgeError(heartbeat_error[0] if heartbeat_error else "lease_rejected")
        if time.time() >= job["deadline"] or time.monotonic() >= self.session_end:
            self.event("result_discarded", "inference_timeout")
            raise BridgeError("inference_timeout")
        if self.stop.is_set():
            error_code = "worker_stopping"
        complete = {"worker_id": self.settings.worker_id, "job_id": job["id"], "lease_token": job["lease_token"]}
        if error_code:
            complete["error"] = error_code
        else:
            complete["result"] = {"text": text, "model": self.settings.model}
        try:
            self._complete(complete, job["deadline"])
        finally:
            text = None
            complete.clear()
            job["messages"] = []
        self.event("job_failed" if error_code else "job_completed", error_code)

    def run(self, *, once=False):
        self.event("worker_started")
        try:
            while not self.stop.is_set() and time.monotonic() < self.session_end - .5:
                response = None
                for attempt in range(3):
                    try:
                        response = self.client.post("poll", self.metadata(),
                            timeout=max(.05, self.session_end - time.monotonic()))
                        break
                    except BridgeError as error:
                        # Same worker_id recovers a still-active initial lease. Started
                        # identities are fenced in process_job, including after success.
                        if not error.retryable or attempt == 2 or self.stop.is_set():
                            raise
                        self.event("poll_retry")
                        self.stop.wait(.25 * (attempt + 1))
                if not isinstance(response, dict) or "job" not in response:
                    raise BridgeError("invalid_response")
                delay = response.get("poll_after_seconds", 2)
                if type(delay) not in {int, float} or not math.isfinite(delay) or not 0 <= delay <= 60:
                    raise BridgeError("invalid_response")
                if response["job"] is not None:
                    self.process_job(response["job"])
                if once:
                    break
                self.stop.wait(min(max(1.0, delay), max(0, self.session_end - time.monotonic())))
        except KeyboardInterrupt:
            self.stop.set()
            self.event("worker_stopping", "worker_stopping")
            return 0
        except BridgeError as error:
            self.event("worker_stopped", error.code)
            return 2
        self.event("worker_stopped")
        return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--studio-url", required=True, help="Fixed Studio HTTPS origin, optionally with a deployment prefix.")
    parser.add_argument("--local-base-url", required=True, help="Fixed loopback runtime base; OpenAI ends /v1, Ollama is root.")
    parser.add_argument("--model", required=True, help="Exact model ID matching the Studio bridge connection.")
    parser.add_argument("--adapter", choices=("openai", "ollama"), default="openai")
    parser.add_argument("--worker-id", default=None, help="Optional process-unique ID; do not reuse across concurrent/crashed processes.")
    parser.add_argument("--device", default="operator-selected local runtime", help="Short hardware label, without credentials.")
    parser.add_argument("--session-seconds", type=int, default=3600, help="Stop after10–86400seconds; default3600. Does not extend platform quotas.")
    parser.add_argument("--local-api-key-env", default="LOCAL_MODEL_API_KEY", help="Environment variable name for the local runtime key.")
    parser.add_argument("--allow-http-localhost", action="store_true", help="Explicitly permit Studio HTTP on loopback for local rehearsal only.")
    parser.add_argument("--once", action="store_true", help="Poll once (including bounded transport recovery), process at most one job, then stop.")
    args = parser.parse_args(argv)
    try:
        settings = Settings(args.studio_url, args.local_base_url, args.model, args.adapter,
            args.worker_id or "gpu-" + secrets.token_hex(12), args.device,
            args.allow_http_localhost, args.session_seconds, args.local_api_key_env).checked()
        client = StudioClient(settings, os.environ.get("STUDIO_GPU_TOKEN", ""))
        return BridgeWorker(settings, client).run(once=args.once)
    except BridgeError as error:
        print(json.dumps({"event": "worker_stopped", "code": error.code, "detail": str(error)}), flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
