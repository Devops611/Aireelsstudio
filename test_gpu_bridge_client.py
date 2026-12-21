"""Real loopback HTTP rehearsal for the portable worker; never contacts a provider."""
from __future__ import annotations

from contextlib import contextmanager
import ast
import copy
import importlib.util
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from unittest import mock

from scripts import gpu_bridge as bridge
from scripts import model_doctor


TOKEN = "fixture-worker-token-abcdefghijklmnopqrstuvwxyz"
LOCAL_KEY = "fixture-local-key-abcdefghijklmnopqrstuvwxyz"
MODEL = "fixture-model"
LEASE = "fixture-lease-token-abcdefghijklmnopqrstuvwxyz"
TEXT = '{"title":"Local fixture","scenes":[{"text":"Keep every word."}]}'
ROOT = Path(__file__).resolve().parent


def fixture_job(**changes):
    job = {"id": "job-fixture", "lease_token": LEASE, "deadline": time.time() + 20,
           "lease_seconds": 30, "model": MODEL,
           "messages": [{"role": "system", "content": "Return a short JSON plan."},
                        {"role": "user", "content": "A controlled fixture prompt."}],
           "max_output_tokens": 128, "json_mode": True, "token_parameter": "max_tokens"}
    job.update(changes)
    return job


class StubState:
    def __init__(self):
        self.job = fixture_job()
        self.requests = []
        self.completed = []
        self.inferences = []
        self.poll_drops = 0
        self.complete_drops = 0
        self.poll_status = 200
        self.heartbeat_reject_after = None
        self.heartbeat_count = 0
        self.inference_delay = 0
        self.inference_status = 200
        self.redirect_to = None
        self.studio_drip = None


@contextmanager
def server_fixture():
    state = StubState()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, code, payload):
            data = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def drop(self):
            self.close_connection = True
            self.connection.shutdown(socket.SHUT_RDWR)
            self.connection.close()

        def do_GET(self):
            state.requests.append(("GET", self.path, dict(self.headers), None))
            if self.path == "/v1/models":
                self.reply(200, {"data": [{"id": MODEL}]})
            elif self.path == "/api/tags":
                self.reply(200, {"models": [{"name": MODEL, "model": MODEL}]})
            else:
                self.reply(404, {"error": "fixture-only"})

        def do_POST(self):
            data = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            body = json.loads(data)
            state.requests.append(("POST", self.path, dict(self.headers), body))
            if self.path.startswith("/api/model-bridge/"):
                if self.headers.get("Authorization") != "Bearer " + TOKEN:
                    return self.reply(403, {"error": "fixture denied", "code": "worker_token_invalid"})
            if self.path.endswith("/model-bridge/poll"):
                if state.studio_drip:
                    try:
                        if state.studio_drip == "headers":
                            self.wfile.write(b"HTTP/1.0 200 OK\r\nX-Slow: ")
                        else:
                            self.wfile.write(b"HTTP/1.0 200 OK\r\nContent-Length: 42\r\nConnection: close\r\n\r\n{")
                        self.wfile.flush()
                        for _ in range(40):
                            self.wfile.write(b"x" if state.studio_drip == "headers" else b" ")
                            self.wfile.flush()
                            time.sleep(.035)
                        self.wfile.write(b"\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}"
                                         if state.studio_drip == "headers" else b"}")
                        self.wfile.flush()
                    except OSError:
                        pass
                    return
                if state.redirect_to:
                    self.send_response(307)
                    self.send_header("Location", state.redirect_to)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if state.poll_status != 200:
                    return self.reply(state.poll_status, {"error": TOKEN + LOCAL_KEY + " SECRET PROMPT", "code": "worker_token_expired"})
                if state.poll_drops:
                    state.poll_drops -= 1
                    return self.drop()
                return self.reply(200, {"job": None if state.completed else state.job, "poll_after_seconds": 2})
            if self.path.endswith("/model-bridge/heartbeat"):
                state.heartbeat_count += 1
                if state.heartbeat_reject_after is not None and state.heartbeat_count > state.heartbeat_reject_after:
                    return self.reply(403, {"error": "fixture lease cancelled", "code": "bridge_job_expired"})
                return self.reply(200, {"ok": True, "lease_seconds": 30, "deadline": state.job["deadline"]})
            if self.path.endswith("/model-bridge/complete"):
                state.completed.append(copy.deepcopy(body))
                if state.complete_drops:
                    state.complete_drops -= 1
                    return self.drop()
                return self.reply(200, {"ok": True})
            if self.path in {"/v1/chat/completions", "/api/chat"}:
                state.inferences.append(copy.deepcopy(body))
                if state.inference_delay:
                    time.sleep(state.inference_delay)
                if state.inference_status != 200:
                    return self.reply(state.inference_status, {"error": TOKEN + LOCAL_KEY + " SECRET PROMPT"})
                if self.path == "/v1/chat/completions":
                    return self.reply(200, {"model": MODEL, "choices": [{"message": {"role": "assistant", "content": TEXT}, "finish_reason": "stop"}]})
                return self.reply(200, {"model": MODEL, "message": {"role": "assistant", "content": TEXT}, "done": True})
            return self.reply(404, {"error": "fixture-only"})

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield state, f"http://127.0.0.1:{httpd.server_port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(2)


def settings_for(origin, adapter="openai"):
    return bridge.Settings(origin, origin + ("/v1" if adapter == "openai" else ""),
        MODEL, adapter=adapter, worker_id="fixture-worker", device="CPU HTTP fixture",
        allow_http_localhost=True, session_seconds=30).checked()


class WorkerProtocolTests(unittest.TestCase):
    def test_studio_header_and_http10_body_drip_obey_absolute_deadline(self):
        for phase in ("headers", "body"):
            with self.subTest(phase=phase), server_fixture() as (state, origin):
                state.studio_drip = phase
                settings = settings_for(origin)
                client = bridge.StudioClient(settings, TOKEN, timeout=.2)
                started = time.monotonic()
                with self.assertRaises(bridge.BridgeError) as raised:
                    client.post("poll", {"worker_id": settings.worker_id})
                self.assertLess(time.monotonic() - started, .8)
                self.assertEqual(raised.exception.code, "network_error")

    def test_studio_dns_resolution_obeys_the_request_deadline_without_connecting(self):
        settings = bridge.Settings("https://studio-dns.example", "http://127.0.0.1:8000/v1",
                                   MODEL, worker_id="fixture-worker")
        client = bridge.StudioClient(settings, TOKEN, timeout=.2)
        release = threading.Event()
        entered = threading.Event()
        def slow_dns(*args, **kwargs):
            entered.set()
            release.wait(2)
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
        started = time.monotonic()
        try:
            with mock.patch("model_providers.socket.getaddrinfo", side_effect=slow_dns), \
                 mock.patch("model_providers.socket.create_connection") as connect:
                with self.assertRaises(bridge.BridgeError) as raised:
                    client.post("poll", {"worker_id": settings.worker_id})
                self.assertEqual(raised.exception.code, "network_error")
                self.assertTrue(entered.is_set())
                self.assertLess(time.monotonic() - started, .8)
                connect.assert_not_called()
        finally:
            release.set()

    def test_studio_https_and_fixed_loopback_runtime_are_required(self):
        for url in ("http://studio.example", "https://user:secret@studio.example", "https://studio.example?key=secret", "https://studio.example/#x"):
            with self.subTest(url=url), self.assertRaises(bridge.BridgeError):
                bridge.endpoint(url)
        with self.assertRaises(bridge.BridgeError):
            bridge.endpoint("http://127.0.0.1:9000")
        self.assertEqual(bridge.endpoint("http://127.0.0.1:9000", allow_http_localhost=True)[0], "http://127.0.0.1:9000")
        for local in ("https://remote.example/v1", "http://169.254.169.254/v1", "http://127.0.0.1/v1/../secret"):
            with self.subTest(local=local), self.assertRaises(bridge.BridgeError):
                bridge.endpoint(local, local_only=True)

    def test_job_schema_rejects_urls_commands_model_override_and_bad_bounds(self):
        invalid = [fixture_job(url="https://attacker.invalid"), fixture_job(command=["sh"]),
                   fixture_job(model="another-model"), fixture_job(deadline=time.time() - 1),
                   fixture_job(deadline=float("nan")), fixture_job(max_output_tokens=True),
                   fixture_job(max_output_tokens=8193), fixture_job(json_mode="true"),
                   fixture_job(token_parameter=[]),
                   fixture_job(messages=[{"role": {}, "content": "reject"}]),
                   fixture_job(messages=[{"role": "tool", "content": "execute"}]),
                   fixture_job(messages=[{"role": "user", "content": [{"type": "image_url"}]}])]
        for job in invalid:
            with self.subTest(keys=list(job)), self.assertRaises(bridge.BridgeError):
                bridge.validate_job(job, MODEL)

    def test_prompt_bound_matches_shared_adapter_content_bytes(self):
        valid = fixture_job(messages=[{"role": "user", "content": "x" * 65536}])
        bridge.validate_job(valid, MODEL)
        with self.assertRaises(bridge.BridgeError):
            bridge.validate_job(fixture_job(messages=[{"role": "user", "content": "x" * 65537}]), MODEL)

    def test_token_expiry_stops_and_never_logs_remote_body_or_secrets(self):
        with server_fixture() as (state, origin):
            state.poll_status = 403
            settings = settings_for(origin)
            events = []
            worker = bridge.BridgeWorker(settings, bridge.StudioClient(settings, TOKEN),
                generate_fn=lambda *args: self.fail("Inference must not start"), emit=events.append)
            self.assertEqual(worker.run(once=True), 2)
            logs = json.dumps(events)
            for secret in (TOKEN, LOCAL_KEY, "SECRET PROMPT"):
                self.assertNotIn(secret, logs)
            self.assertIn("authorization_rejected", logs)
            self.assertEqual(len(state.requests), 1)

    def test_redirect_is_not_followed_and_worker_token_stays_on_studio(self):
        with server_fixture() as (state, origin), server_fixture() as (other, other_origin):
            state.redirect_to = other_origin + "/stolen"
            settings = settings_for(origin)
            with self.assertRaises(bridge.BridgeError) as raised:
                bridge.StudioClient(settings, TOKEN).post("poll", {"worker_id": "fixture"})
            self.assertEqual(raised.exception.code, "request_rejected")
            self.assertFalse(other.requests)

    def test_invalid_job_is_reported_with_fixed_code_without_running_inference(self):
        with server_fixture() as (state, origin):
            state.job["url"] = "https://attacker.invalid"
            settings = settings_for(origin)
            worker = bridge.BridgeWorker(settings, bridge.StudioClient(settings, TOKEN),
                generate_fn=lambda *args: self.fail("Inference must not start"), emit=lambda event: None)
            self.assertEqual(worker.run(once=True), 2)
            self.assertEqual(state.completed[0]["error"], "invalid_response")
            self.assertNotIn("url", state.completed[0])

    def test_initial_poll_and_identical_completion_recover_without_second_inference(self):
        with server_fixture() as (state, origin):
            state.poll_drops = state.complete_drops = 1
            settings = settings_for(origin)
            calls = []
            worker = bridge.BridgeWorker(settings, bridge.StudioClient(settings, TOKEN),
                generate_fn=lambda *args: calls.append(1) or TEXT, emit=lambda event: None)
            self.assertEqual(worker.run(once=True), 0)
            self.assertEqual(calls, [1])
            self.assertEqual(len(state.completed), 2)
            self.assertEqual(state.completed[0], state.completed[1])
            self.assertEqual(sum(path.endswith("/poll") for _, path, _, _ in state.requests), 2)

    def test_duplicate_started_job_is_fenced(self):
        with server_fixture() as (state, origin):
            settings = settings_for(origin)
            calls = []
            worker = bridge.BridgeWorker(settings, bridge.StudioClient(settings, TOKEN),
                generate_fn=lambda *args: calls.append(1) or TEXT, emit=lambda event: None)
            worker.process_job(state.job)
            with self.assertRaises(bridge.BridgeError) as raised:
                worker.process_job(state.job)
            self.assertEqual(raised.exception.code, "duplicate_job")
            self.assertEqual(calls, [1])

    def test_cancelled_lease_discards_a_late_result(self):
        with server_fixture() as (state, origin):
            state.job["lease_seconds"] = 3
            state.heartbeat_reject_after = 1
            settings = settings_for(origin)
            calls = []
            def inference(*args):
                calls.append(1)
                time.sleep(1.25)
                return TEXT
            events = []
            worker = bridge.BridgeWorker(settings, bridge.StudioClient(settings, TOKEN),
                generate_fn=inference, emit=events.append)
            self.assertEqual(worker.run(once=True), 2)
            self.assertEqual(calls, [1])
            self.assertFalse(state.completed)
            self.assertTrue(any(event["event"] == "result_discarded" for event in events))

    def test_inference_exception_is_sanitized_and_not_retried(self):
        with server_fixture() as (state, origin):
            settings = settings_for(origin)
            calls = []
            def inference(*args):
                calls.append(1)
                raise RuntimeError(TOKEN + LOCAL_KEY + " SECRET PROMPT")
            events = []
            worker = bridge.BridgeWorker(settings, bridge.StudioClient(settings, TOKEN),
                generate_fn=inference, emit=events.append)
            self.assertEqual(worker.run(once=True), 0)
            self.assertEqual(calls, [1])
            self.assertEqual(state.completed[0]["error"], "inference_failed")
            self.assertNotIn(TOKEN, json.dumps(events))

    def test_session_deadline_prevents_new_claim(self):
        with server_fixture() as (state, origin):
            settings = settings_for(origin)
            worker = bridge.BridgeWorker(settings, bridge.StudioClient(settings, TOKEN), emit=lambda event: None)
            worker.session_end = time.monotonic() - 1
            self.assertEqual(worker.run(once=True), 0)
            self.assertFalse(state.requests)

    def test_cli_configuration_failure_is_sanitized(self):
        env = os.environ.copy()
        env["STUDIO_GPU_TOKEN"] = TOKEN
        result = subprocess.run([sys.executable, str(ROOT / "scripts/gpu_bridge.py"),
            "--studio-url", "https://user:secret@studio.invalid", "--local-base-url", "http://127.0.0.1:8000/v1",
            "--model", MODEL, "--once"], capture_output=True, text=True, env=env, timeout=10)
        self.assertEqual(result.returncode, 2)
        self.assertNotIn(TOKEN, result.stdout + result.stderr)
        self.assertNotIn("user:secret", result.stdout + result.stderr)


@unittest.skipUnless(importlib.util.find_spec("model_providers"), "shared model adapter not present yet")
class SharedAdapterHTTPTests(unittest.TestCase):
    def test_worker_never_delivers_a_local_runtime_key_echo(self):
        with server_fixture() as (state, origin), \
             mock.patch.dict(os.environ, {"LOCAL_MODEL_API_KEY": "  " + LOCAL_KEY + "  "}), \
             mock.patch.object(sys.modules[__name__], "TEXT", LOCAL_KEY):
            settings = settings_for(origin)
            events = []
            worker = bridge.BridgeWorker(settings, bridge.StudioClient(settings, TOKEN), emit=events.append)
            self.assertEqual(worker.run(once=True), 0)
            self.assertEqual(len(state.inferences), 1)
            self.assertEqual(state.completed[0]["error"], "inference_failed")
            self.assertNotIn("result", state.completed[0])
            self.assertNotIn(LOCAL_KEY, json.dumps(state.completed) + json.dumps(events))

    def test_doctor_never_prints_a_model_list_echo_of_the_local_key(self):
        with server_fixture() as (state, origin), \
             mock.patch.dict(os.environ, {"LOCAL_MODEL_API_KEY": "  " + LOCAL_KEY + "  "}), \
             mock.patch.object(sys.modules[__name__], "MODEL", LOCAL_KEY), \
             mock.patch.object(model_doctor, "gpu_observations", return_value={"status": "not_detected", "devices": []}):
            result = model_doctor.report(adapter="openai", base_url=origin + "/v1", network=True)
            self.assertEqual(result["network"]["status"], "discovery_failed")
            self.assertEqual(result["network"]["models"], [])
            self.assertNotIn(LOCAL_KEY, json.dumps(result))

    def test_actual_portable_cli_completes_one_job_without_printing_sensitive_data(self):
        with server_fixture() as (state, origin):
            env = os.environ.copy()
            env.update({"STUDIO_GPU_TOKEN": TOKEN, "LOCAL_MODEL_API_KEY": LOCAL_KEY})
            result = subprocess.run([sys.executable, str(ROOT / "scripts/gpu_bridge.py"),
                "--studio-url", origin, "--local-base-url", origin + "/v1", "--model", MODEL,
                "--allow-http-localhost", "--session-seconds", "30", "--once"],
                capture_output=True, text=True, env=env, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(len(state.inferences), 1)
            self.assertEqual(state.completed[0]["result"]["text"], TEXT)
            for secret in (TOKEN, LOCAL_KEY, "controlled fixture prompt", "Keep every word"):
                self.assertNotIn(secret, result.stdout + result.stderr)

    def test_openai_worker_calls_real_local_http_adapter_and_separates_credentials(self):
        with server_fixture() as (state, origin), mock.patch.dict(os.environ, {"LOCAL_MODEL_API_KEY": LOCAL_KEY}):
            settings = settings_for(origin)
            events = []
            worker = bridge.BridgeWorker(settings, bridge.StudioClient(settings, TOKEN), emit=events.append)
            self.assertEqual(worker.run(once=True), 0)
            self.assertEqual(len(state.inferences), 1)
            self.assertEqual(state.inferences[0]["model"], MODEL)
            self.assertEqual(state.completed[0]["result"], {"text": TEXT, "model": MODEL})
            for _, path, headers, _ in state.requests:
                self.assertEqual(headers.get("Authorization"), "Bearer " + (LOCAL_KEY if path == "/v1/chat/completions" else TOKEN))
            self.assertNotIn(TOKEN, json.dumps(events))
            self.assertNotIn("controlled fixture prompt", json.dumps(events))

    def test_native_ollama_uses_nonstreaming_chat_on_fixed_root(self):
        with server_fixture() as (state, origin):
            settings = settings_for(origin, "ollama")
            worker = bridge.BridgeWorker(settings, bridge.StudioClient(settings, TOKEN), emit=lambda event: None)
            self.assertEqual(worker.run(once=True), 0)
            self.assertEqual(len(state.inferences), 1)
            self.assertIs(state.inferences[0]["stream"], False)
            self.assertEqual(state.completed[0]["result"]["text"], TEXT)
            self.assertTrue(any(path == "/api/chat" for _, path, _, _ in state.requests))

    def test_doctor_discovery_is_read_only_and_does_not_generate(self):
        with server_fixture() as (state, origin), mock.patch.object(model_doctor, "gpu_observations", return_value={"status": "not_detected", "devices": []}):
            for adapter, base in (("openai", origin + "/v1"), ("ollama", origin)):
                result = model_doctor.report(adapter=adapter, base_url=base, network=True)
                self.assertEqual(result["network"]["status"], "discovery_succeeded")
                self.assertEqual(result["network"]["models"], [{"id": MODEL}])
                self.assertFalse(result["network"]["actual_chat_tested"])
            self.assertFalse(state.inferences)
            self.assertTrue(all(method == "GET" for method, _, _, _ in state.requests))


class DoctorHardwareTests(unittest.TestCase):
    def test_gpu_report_distinguishes_p100_from_vllm_architecture_floor(self):
        fixture = subprocess.CompletedProcess([], 0, "Tesla P100, 16384, 570.12, 6.0\nTesla T4, 15360, 570.12, 7.5\n", "")
        with mock.patch.object(model_doctor.shutil, "which", return_value="/fixture/nvidia-smi"), \
             mock.patch.object(model_doctor.subprocess, "run", return_value=fixture) as run:
            result = model_doctor.gpu_observations()
        self.assertFalse(result["devices"][0]["vllm_current_nvidia_architecture_floor"])
        self.assertTrue(result["devices"][1]["vllm_current_nvidia_architecture_floor"])
        self.assertEqual(run.call_count, 1)
        self.assertFalse(run.call_args.kwargs.get("shell", False))

    def test_default_doctor_has_no_model_requests(self):
        with mock.patch.object(model_doctor, "gpu_observations", return_value={"status": "not_detected", "devices": []}):
            result = model_doctor.report()
        self.assertEqual(result["network"]["status"], "not_requested")
        self.assertFalse(result["network"]["enabled"])


class KaggleNotebookTests(unittest.TestCase):
    def test_notebook_is_clean_and_starts_nothing_by_default(self):
        notebook = json.loads((ROOT / "notebooks/Kaggle-GPU-Bridge.ipynb").read_text())
        self.assertEqual(notebook["nbformat"], 4)
        code = []
        for cell in notebook["cells"]:
            if cell["cell_type"] == "code":
                self.assertIsNone(cell["execution_count"])
                self.assertEqual(cell["outputs"], [])
                ast.parse(cell["source"])
                code.append(cell["source"])
        config = code[0]
        namespace = {}
        exec(compile(config, "kaggle-config", "exec"), namespace)
        self.assertFalse(namespace["START_RUNTIME"])
        self.assertFalse(namespace["START_WORKER"])
        self.assertEqual(namespace["RUNTIME"], "existing")
        self.assertNotIn(TOKEN, json.dumps(notebook))

    def test_notebook_extraction_accepts_only_a_bounded_contained_kit(self):
        notebook = json.loads((ROOT / "notebooks/Kaggle-GPU-Bridge.ipynb").read_text())
        extraction = next(cell["source"] for cell in notebook["cells"]
                          if cell["cell_type"] == "code" and cell["source"].startswith("# 2. Extract"))
        for malicious in (None, "traversal", "symlink"):
            with self.subTest(malicious=malicious), tempfile.TemporaryDirectory() as temporary:
                base = Path(temporary)
                archive_path = base / "kit.zip"
                work = base / "isolated"
                work.mkdir()
                with zipfile.ZipFile(archive_path, "w") as archive:
                    archive.writestr("kit/model_providers.py", "# controlled fixture")
                    archive.writestr("kit/scripts/gpu_bridge.py", "# controlled fixture")
                    if malicious == "traversal":
                        archive.writestr("../escaped.txt", "must not escape")
                    elif malicious == "symlink":
                        link = zipfile.ZipInfo("kit/symlink")
                        link.create_system = 3
                        link.external_attr = (stat.S_IFLNK | 0o777) << 16
                        archive.writestr(link, "/tmp/outside")
                namespace = {"KIT_ZIP": archive_path, "Path": Path}
                with mock.patch("tempfile.mkdtemp", return_value=str(work)), mock.patch("builtins.print"):
                    if malicious:
                        with self.assertRaises(RuntimeError):
                            exec(compile(extraction, "kaggle-extraction", "exec"), namespace)
                    else:
                        exec(compile(extraction, "kaggle-extraction", "exec"), namespace)
                        self.assertEqual(namespace["KIT_ROOT"], work / "kit")
                self.assertFalse((base / "escaped.txt").exists())


if __name__ == "__main__":
    unittest.main()
