"""Black-box acceptance tests for Real-Time Canvas Live Preview, Studio Sync,
Gateway /api/wan/status, and Wan 2.2 Video Server CORS / Range support.

Does NOT require local ffmpeg, ffprobe, GPU, or external internet.
"""
from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.parse import quote
import zlib

try:
    from playwright.sync_api import sync_playwright
    PLAYWRIGHT_AVAILABLE = True
except Exception:
    PLAYWRIGHT_AVAILABLE = False

ROOT = Path(__file__).resolve().parent
PASSWORD = "a-long-local-test-password"

# Allows loopback calls (127.0.0.1 / localhost) for local Wan test server,
# while strictly blocking all external / provider networking.
LOOPBACK_ONLY_SERVER_BOOT = r"""
import os
from pathlib import Path
import smtplib
import urllib.parse
import urllib.request

_orig_urlopen = urllib.request.urlopen

def _is_loopback(url_or_req):
    raw = url_or_req.full_url if hasattr(url_or_req, 'full_url') else str(url_or_req)
    parsed = urllib.parse.urlsplit(raw)
    return parsed.hostname in ('127.0.0.1', 'localhost', '::1')

def guarded_urlopen(url_or_req, *args, **kwargs):
    if _is_loopback(url_or_req):
        return _orig_urlopen(url_or_req, *args, **kwargs)
    Path(os.environ['STUDIO_TEST_OUTBOUND_MARKER']).write_text('External provider call blocked.')
    raise RuntimeError('External provider networking is forbidden in acceptance tests.')

def forbidden(*args, **kwargs):
    Path(os.environ['STUDIO_TEST_OUTBOUND_MARKER']).write_text('External provider call blocked.')
    raise RuntimeError('External provider networking is forbidden in acceptance tests.')

smtplib.SMTP = forbidden
smtplib.SMTP_SSL = forbidden
urllib.request.urlopen = guarded_urlopen
import gateway
gateway.asset_store.client = forbidden
gateway.billing._stripe_request = forbidden
gateway.publishing.request = forbidden
gateway.main()
"""


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _png_fixture(width: int = 120, height: int = 160, rgb: tuple[int, int, int] = (28, 130, 190)) -> bytes:
    def chunk(kind: bytes, value: bytes) -> bytes:
        data = kind + value
        return struct.pack("!I", len(value)) + data + struct.pack("!I", zlib.crc32(data) & 0xFFFFFFFF)

    row = b"\x00" + bytes(rgb) * width
    pixels = row * height
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack("!IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(pixels))
        + chunk(b"IEND", b"")
    )


class _GatewayHarness:
    def __init__(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.state = Path(self.directory.name)
        self.outbound_marker = self.state / "blocked-external-call"
        self.port = _free_port()
        self.origin = f"http://127.0.0.1:{self.port}"
        self.env = {
            "PATH": os.getenv("PATH", "/usr/bin:/bin"),
            "PYTHONUNBUFFERED": "1",
            "STUDIO_STATE": str(self.state),
            "STUDIO_ENV": "development",
            "PUBLIC_ORIGIN": self.origin,
            "BIND": "127.0.0.1",
            "PORT": str(self.port),
            "DATABASE_URL": "",
            "MAIL_MODE": "file",
            "MAIL_WORKER": "0",
            "LOCAL_RENDER_WORKERS": "0",
            "PUBLISH_WORKER": "0",
            "ENABLE_LIVE_PUBLISH": "0",
            "BILLING_MODE": "sandbox",
            "STORAGE_DRIVER": "local",
            "SECURE_COOKIE": "0",
            "REQUIRE_EMAIL_VERIFICATION": "0",
            "ADMIN_USER_IDS": "",
            "STUDIO_TEST_OUTBOUND_MARKER": str(self.outbound_marker),
        }
        self.log = (self.state / "gateway.log").open("ab")
        self.process: subprocess.Popen | None = None

    def start(self) -> None:
        self.process = subprocess.Popen(
            [sys.executable, "-c", LOOPBACK_ONLY_SERVER_BOOT],
            cwd=ROOT,
            env=self.env,
            stdin=subprocess.DEVNULL,
            stdout=self.log,
            stderr=self.log,
        )
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                self.log.flush()
                tail = (self.state / "gateway.log").read_text(errors="replace")[-2000:]
                raise RuntimeError(f"Gateway exited prematurely:\n{tail}")
            try:
                status, _, _ = self.call("/readyz")
                if status == 200:
                    return
            except (OSError, http.client.HTTPException):
                pass
            time.sleep(0.05)
        raise RuntimeError("Gateway did not become ready within 15s")

    def stop(self) -> None:
        if self.process is not None:
            if self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=5)
            self.process = None

    def cleanup(self) -> None:
        self.stop()
        try:
            self.log.close()
        finally:
            self.directory.cleanup()

    def call(
        self,
        path: str,
        body: dict | None = None,
        *,
        user: dict | None = None,
        method: str | None = None,
        headers: dict | None = None,
    ):
        req_headers = {"Origin": self.origin, "Content-Type": "application/json"}
        if user:
            req_headers["Cookie"] = user["cookie"]
        if headers:
            req_headers.update(headers)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            conn.request(
                method or ("GET" if body is None else "POST"),
                path,
                body=None if body is None else json.dumps(body).encode("utf-8"),
                headers=req_headers,
            )
            resp = conn.getresponse()
            raw = resp.read()
            ctype = resp.getheader("Content-Type", "")
            val = json.loads(raw) if raw and "application/json" in ctype else raw
            return resp.status, val, resp.headers
        finally:
            conn.close()

    def register(self, name: str) -> dict:
        email = f"{name}@example.test"
        status, _, headers = self.call("/auth/register", {"email": email, "password": PASSWORD})
        if status != 200:
            raise AssertionError(f"Register failed: {status}")
        cookie = headers["Set-Cookie"].split(";", 1)[0]
        return {"email": email, "cookie": cookie}


class _WanServerHarness:
    def __init__(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.output_dir = Path(self.directory.name)
        self.port = _free_port()
        self.origin = f"http://127.0.0.1:{self.port}"
        self.log = (self.output_dir / "wan.log").open("ab")
        self.process: subprocess.Popen | None = None

    def start(self) -> None:
        self.process = subprocess.Popen(
            [
                sys.executable,
                str(ROOT / "scripts" / "wan_video_server.py"),
                "--host",
                "127.0.0.1",
                "--port",
                str(self.port),
                "--output-dir",
                str(self.output_dir),
                "--no-load",
            ],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=self.log,
            stderr=self.log,
        )
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                self.log.flush()
                tail = (self.output_dir / "wan.log").read_text(errors="replace")[-1500:]
                raise RuntimeError(f"Wan server exited prematurely:\n{tail}")
            try:
                status, _, _ = self.request("GET", "/health")
                if status == 200:
                    return
            except (OSError, http.client.HTTPException):
                pass
            time.sleep(0.05)
        raise RuntimeError("Wan server did not become ready within 10s")

    def cleanup(self) -> None:
        if self.process is not None:
            if self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=5)
            self.process = None
        try:
            self.log.close()
        finally:
            self.directory.cleanup()

    def request(self, method: str, path: str, headers: dict | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, headers=headers or {})
            resp = conn.getresponse()
            body = resp.read()
            return resp.status, body, resp.headers
        finally:
            conn.close()


class WanServerAndGatewayAPITests(unittest.TestCase):
    def setUp(self) -> None:
        self.wan = _WanServerHarness()
        self.wan.start()
        self.addCleanup(self.wan.cleanup)
        self.gw = _GatewayHarness()
        self.gw.start()
        self.addCleanup(self.gw.cleanup)
        self.user = self.gw.register("wan-api-user")

    def tearDown(self) -> None:
        self.assertFalse(
            self.gw.outbound_marker.exists(),
            "Gateway attempted an external non-loopback network call.",
        )

    def _assert_cors_headers(self, headers, *, is_video: bool = False) -> None:
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "*")
        methods = (headers.get("Access-Control-Allow-Methods") or "").upper()
        for m in ("GET", "POST", "HEAD", "OPTIONS"):
            self.assertIn(m, methods)
        allow_hdrs = (headers.get("Access-Control-Allow-Headers") or "").lower()
        self.assertIn("content-type", allow_hdrs)
        self.assertIn("range", allow_hdrs)
        expose_hdrs = (headers.get("Access-Control-Expose-Headers") or "").lower()
        for h in ("content-range", "content-length", "accept-ranges"):
            self.assertIn(h, expose_hdrs)
        if is_video:
            self.assertIn("origin", (headers.get("Vary") or "").lower())
            self.assertIn("no-store", (headers.get("Cache-Control") or "").lower())

    def test_wan_video_server_options_head_cors_and_byte_ranges(self) -> None:
        payload = bytes((i * 37) % 256 for i in range(2048))
        (self.wan.output_dir / "scene_001.mp4").write_bytes(payload)

        # Preflight OPTIONS
        status, body, headers = self.wan.request("OPTIONS", "/videos/scene_001.mp4")
        self.assertEqual(status, 204)
        self.assertEqual(body, b"")
        self._assert_cors_headers(headers)

        # HEAD returns metadata without body
        status, body, headers = self.wan.request("HEAD", "/videos/scene_001.mp4")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"")
        self.assertEqual(headers.get("Accept-Ranges"), "bytes")
        self.assertEqual(int(headers.get("Content-Length", "0")), len(payload))
        self._assert_cors_headers(headers, is_video=True)

        # Full GET
        status, body, headers = self.wan.request("GET", "/videos/scene_001.mp4")
        self.assertEqual(status, 200)
        self.assertEqual(body, payload)
        self.assertEqual(headers.get("Accept-Ranges"), "bytes")
        self._assert_cors_headers(headers, is_video=True)

        # Partial byte Range (prefix)
        status, body, headers = self.wan.request(
            "GET", "/videos/scene_001.mp4", headers={"Range": "bytes=0-127"}
        )
        self.assertEqual(status, 206)
        self.assertEqual(body, payload[:128])
        self.assertEqual(headers.get("Content-Range"), f"bytes 0-127/{len(payload)}")
        self.assertEqual(int(headers.get("Content-Length", "0")), 128)
        self._assert_cors_headers(headers, is_video=True)

        # Partial byte Range (open-ended tail)
        status, body, headers = self.wan.request(
            "GET", "/videos/scene_001.mp4", headers={"Range": "bytes=1900-"}
        )
        self.assertEqual(status, 206)
        self.assertEqual(body, payload[1900:])
        self.assertEqual(headers.get("Content-Range"), f"bytes 1900-{len(payload) - 1}/{len(payload)}")
        self._assert_cors_headers(headers, is_video=True)

        # Out-of-range -> 416
        status, _, headers = self.wan.request(
            "GET", "/videos/scene_001.mp4", headers={"Range": "bytes=5000-5100"}
        )
        self.assertEqual(status, 416)
        self.assertEqual(headers.get("Content-Range"), f"bytes */{len(payload)}")
        self._assert_cors_headers(headers, is_video=True)

        # /health includes CORS headers
        status, body, headers = self.wan.request("GET", "/health")
        self.assertEqual(status, 200)
        self._assert_cors_headers(headers)
        self.assertTrue(json.loads(body)["ok"])

    def test_gateway_wan_status_and_existing_workbench_routes(self) -> None:
        # Unauthenticated /api/wan/status must reject
        status, _, _ = self.gw.call("/api/wan/status")
        self.assertEqual(status, 401)

        # Authenticated /api/wan/status with local Wan server URL returns 200 JSON (no NameError)
        encoded = quote(self.wan.origin, safe="")
        status, data, _ = self.gw.call(f"/api/wan/status?url={encoded}", user=self.user)
        self.assertEqual(status, 200, data)
        self.assertTrue(data["ok"])
        self.assertEqual(data["ready"], False)
        self.assertEqual(data["jobs"], [])
        self.assertEqual(data["server_url"], self.wan.origin)

        # Omitted, blank, and whitespace ?url= return 200 JSON cleanly
        for blank_path in ("/api/wan/status", "/api/wan/status?url=", "/api/wan/status?url=%20%20"):
            with self.subTest(path=blank_path):
                status, data, _ = self.gw.call(blank_path, user=self.user)
                self.assertEqual(status, 200, data)
                self.assertEqual(
                    data,
                    {
                        "ok": False,
                        "ready": False,
                        "model": "",
                        "gpus": 0,
                        "error": "",
                        "server_url": "",
                        "jobs": [],
                    },
                )

        # CSP media-src on /studio and /workbench.html allows loopback HTTP Wan 2.2 servers and https tunnels
        for ui_path in ("/studio", "/workbench.html"):
            with self.subTest(csp_path=ui_path):
                status, _, headers = self.gw.call(ui_path, user=self.user)
                self.assertEqual(status, 200)
                csp = headers.get("Content-Security-Policy") or ""
                media_src = next(
                    (part.strip() for part in csp.split(";") if part.strip().startswith("media-src")),
                    "",
                )
                for token in ("'self'", "https:", "http://127.0.0.1:*", "http://localhost:*", "blob:"):
                    self.assertIn(token, media_src, f"Missing {token} in CSP media-src: {csp}")

        # Existing documented contracts remain intact
        status, caps, _ = self.gw.call("/api/video/capabilities", user=self.user)
        self.assertEqual(status, 200)
        self.assertEqual(caps["max_duration_seconds"], 240)
        self.assertEqual(caps["studio"]["aspect_ratios"], ["9:16"])

        status, projects, _ = self.gw.call("/api/projects", user=self.user)
        self.assertEqual(status, 200)
        self.assertEqual(projects, [])

        status, media, _ = self.gw.call("/api/studio/media", user=self.user)
        self.assertEqual(status, 200)
        self.assertEqual(media, [])

        # Style library endpoints with empty query strings must return 200 JSON (not 400 parse_qs error)
        for style_path in ("/api/style-library", "/api/style-library/10"):
            with self.subTest(style_path=style_path):
                status, style_data, _ = self.gw.call(style_path, user=self.user)
                self.assertEqual(status, 200, style_data)
                self.assertIsInstance(style_data, dict)

        for asset_path in (
            "/workbench.html",
            "/studio",
            "/live-preview.js",
            "/workbench.js",
            "/workbench.css",
            "/creator.js",
            "/ai-chat.js",
        ):
            with self.subTest(path=asset_path):
                status, raw, _ = self.gw.call(asset_path, user=self.user)
                self.assertEqual(status, 200)
                self.assertGreater(len(raw), 100)


@unittest.skipUnless(PLAYWRIGHT_AVAILABLE, "Playwright is required for headless Chromium verification")
class LivePreviewWorkbenchBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.gw = _GatewayHarness()
        cls.gw.start()
        cls.user = cls.gw.register("pw-workbench-user")
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.browser.close()
        finally:
            try:
                cls.pw.stop()
            finally:
                cls.gw.cleanup()

    def tearDown(self) -> None:
        self.assertFalse(
            self.gw.outbound_marker.exists(),
            "Gateway attempted an external non-loopback network call.",
        )

    def _open_studio(self, viewport=(1440, 900), routes=None):
        cookie_name, cookie_value = self.user["cookie"].split("=", 1)
        context = self.browser.new_context(viewport={"width": viewport[0], "height": viewport[1]})
        context.add_cookies(
            [
                {
                    "name": cookie_name,
                    "value": cookie_value,
                    "url": self.gw.origin,
                    "httpOnly": True,
                    "sameSite": "Lax",
                }
            ]
        )
        page = context.new_page()
        page_errors: list[str] = []
        console_errors: list[str] = []
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on(
            "console",
            lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
        )
        if routes:
            for pattern, handler in routes:
                page.route(pattern, handler)

        self.addCleanup(context.close)
        page.goto(f"{self.gw.origin}/studio", wait_until="domcontentloaded")
        page.wait_for_function(
            """() => Boolean(
                window.StudioCreator &&
                window.StudioWorkbenchUI &&
                window.StudioLivePreview &&
                document.getElementById('wb-live-canvas') &&
                !document.getElementById('editing-controls').disabled
            )""",
            timeout=15000,
        )
        return page, page_errors, console_errors

    def _assert_clean_logs(
        self,
        page_errors: list[str],
        console_errors: list[str],
        *,
        allow_404_console: bool = False,
    ) -> None:
        self.assertEqual(page_errors, [], f"Unexpected uncaught page errors: {page_errors}")
        filtered = (
            [e for e in console_errors if "404" not in e and "Failed to load resource" not in e]
            if allow_404_console
            else console_errors
        )
        self.assertEqual(filtered, [], f"Unexpected console errors: {filtered}")

    def _canvas_fingerprint(self, page) -> dict:
        return page.evaluate(
            """() => {
                const c = document.getElementById('wb-live-canvas');
                const ctx = c.getContext('2d');
                const w = c.width, h = c.height;
                const data = ctx.getImageData(0, 0, w, h).data;
                let hash = 2166136261 >>> 0;
                let nonBlack = 0;
                let samples = 0;
                const step = Math.max(1, Math.floor(data.length / (4 * 800)));
                for (let i = 0; i < data.length; i += 4 * step) {
                    const r = data[i], g = data[i + 1], b = data[i + 2], a = data[i + 3];
                    hash = Math.imul(hash ^ ((r << 16) | (g << 8) | b ^ a), 16777619) >>> 0;
                    if (r + g + b > 15 && a > 0) nonBlack++;
                    samples++;
                }
                return { width: w, height: h, hash, nonBlackRatio: nonBlack / Math.max(1, samples) };
            }"""
        )

    def _make_webm_bytes(self, page, color: str = "#22d3ee") -> bytes:
        arr = page.evaluate(
            """async (fillColor) => {
                const c = document.createElement('canvas');
                c.width = 96; c.height = 96;
                const ctx = c.getContext('2d');
                const stream = c.captureStream(15);
                const rec = new MediaRecorder(stream, { mimeType: 'video/webm' });
                const chunks = [];
                rec.ondataavailable = e => { if (e.data.size) chunks.push(e.data); };
                const done = new Promise(r => { rec.onstop = r; });
                rec.start();
                for (let i = 0; i < 8; i++) {
                    ctx.fillStyle = i % 2 === 0 ? fillColor : '#0f172a';
                    ctx.fillRect(0, 0, 96, 96);
                    ctx.fillStyle = '#ffffff';
                    ctx.fillRect(10 + i * 6, 24, 20, 20);
                    await new Promise(r => setTimeout(r, 45));
                }
                rec.stop();
                await done;
                const blob = new Blob(chunks, { type: 'video/webm' });
                return Array.from(new Uint8Array(await blob.arrayBuffer()));
            }""",
            color,
        )
        return bytes(arr)

    def test_aspect_ratios_and_responsive_stage_framing(self) -> None:
        expected_ratios = {
            "9:16": 9 / 16,
            "16:9": 16 / 9,
            "21:9": 1920 / 820,
            "1:1": 1.0,
            "4:5": 4 / 5,
        }
        for vp in ((1440, 900), (960, 720), (540, 820)):
            page, page_errors, console_errors = self._open_studio(viewport=vp)
            for ratio_key, target_ratio in expected_ratios.items():
                with self.subTest(viewport=vp, ratio=ratio_key):
                    page.select_option("#aspect_ratio", ratio_key)
                    page.wait_for_timeout(120)
                    metrics = page.evaluate(
                        """() => {
                            const canvas = document.getElementById('wb-live-canvas');
                            const wrap = document.getElementById('wb-live-stage-wrap');
                            const controls = document.querySelector('.wb-live-controls');
                            const stage = document.querySelector('.wb-stage');
                            const preview = document.querySelector('.wb-preview');
                            const timeline = document.getElementById('wb-timeline');
                            const rightPanel = document.getElementById('wb-right-director');
                            const spec = document.getElementById('wb-preview-spec');
                            const cr = canvas.getBoundingClientRect();
                            const wr = wrap.getBoundingClientRect();
                            const ctrlR = controls.getBoundingClientRect();
                            const pr = preview.getBoundingClientRect();
                            const tr = timeline.getBoundingClientRect();
                            const rr = rightPanel.getBoundingClientRect();
                            return {
                                backingW: canvas.width,
                                backingH: canvas.height,
                                canvasBoxSizing: getComputedStyle(canvas).boxSizing,
                                rectW: cr.width,
                                rectH: cr.height,
                                rectLeft: cr.left,
                                rectRight: cr.right,
                                rectTop: cr.top,
                                rectBottom: cr.bottom,
                                wrapLeft: wr.left,
                                wrapRight: wr.right,
                                wrapTop: wr.top,
                                wrapBottom: wr.bottom,
                                ctrlW: ctrlR.width,
                                ctrlH: ctrlR.height,
                                ctrlTop: ctrlR.top,
                                ctrlBottom: ctrlR.bottom,
                                ctrlRight: ctrlR.right,
                                previewH: pr.height,
                                previewW: pr.width,
                                previewBottom: pr.bottom,
                                timelineH: tr.height,
                                timelineW: tr.width,
                                timelineTop: tr.top,
                                timelineBottom: tr.bottom,
                                rightH: rr.height,
                                rightW: rr.width,
                                rightTop: rr.top,
                                stageOverflowY: stage.scrollHeight > stage.clientHeight + 2,
                                stageOverflowX: stage.scrollWidth > stage.clientWidth + 2,
                                specText: spec ? spec.textContent : '',
                                innerW: window.innerWidth,
                            };
                        }"""
                    )
                    backing_ratio = metrics["backingW"] / metrics["backingH"]
                    rect_ratio = metrics["rectW"] / metrics["rectH"]
                    self.assertEqual(metrics["canvasBoxSizing"], "content-box")
                    self.assertLess(abs(backing_ratio - target_ratio), 0.02)
                    self.assertLess(abs(rect_ratio - target_ratio), 0.02)
                    self.assertGreater(metrics["rectW"], 50)
                    self.assertGreater(metrics["rectH"], 50)
                    self.assertGreaterEqual(metrics["rectLeft"], metrics["wrapLeft"] - 2)
                    self.assertLessEqual(metrics["rectRight"], metrics["wrapRight"] + 2)
                    self.assertGreaterEqual(metrics["rectTop"], metrics["wrapTop"] - 2)
                    self.assertLessEqual(metrics["rectBottom"], metrics["wrapBottom"] + 2)
                    self.assertLessEqual(metrics["rectBottom"], metrics["ctrlTop"] + 2)
                    self.assertGreater(metrics["ctrlH"], 20)
                    self.assertLessEqual(metrics["ctrlBottom"], metrics["wrapBottom"] + 2)
                    self.assertLessEqual(metrics["ctrlRight"], metrics["innerW"] + 2)
                    self.assertGreaterEqual(metrics["previewH"], 140)
                    self.assertGreaterEqual(metrics["timelineH"], 120)
                    self.assertGreaterEqual(metrics["rightH"], 140)
                    if vp[0] <= 1020:
                        self.assertGreaterEqual(metrics["timelineTop"], metrics["previewBottom"] - 2)
                        self.assertGreaterEqual(metrics["rightTop"], metrics["timelineBottom"] - 2)
                    self.assertFalse(metrics["stageOverflowY"], f"Stage vertical overflow at {vp} {ratio_key}")
                    self.assertFalse(metrics["stageOverflowX"], f"Stage horizontal overflow at {vp} {ratio_key}")
                    self.assertIn(ratio_key, metrics["specText"])
            self._assert_clean_logs(page_errors, console_errors)

    def test_scene_durations_transitions_visual_kinds_recipes_captions_and_audio_mood(self) -> None:
        page, page_errors, console_errors = self._open_studio()
        doc = {
            "settings": {
                "title": "Canvas Rich Test",
                "script": (
                    "Lightbulb discovery sparks the morning.\n"
                    "Three connected steps build the pipeline.\n"
                    "Analytics charts prove real growth.\n"
                    "Three dimensional cube spins in space."
                ),
                "target_seconds": 18,
                "pacing_mode": "natural",
                "style": "cinematic",
                "transition": "fade",
                "language": "en",
                "reference_style": "",
                "voice_provider": "offline",
                "voice_gender": "female",
                "speed": 0,
                "alignment": "native",
                "caption_mode": "karaoke",
                "voice_volume": 1,
                "music_volume": 1,
                "music": True,
                "sfx": True,
                "music_mood": "cinematic",
                "aspect_ratio": "9:16",
            },
            "scenes": [
                {
                    "narration": "Lightbulb discovery sparks the morning.",
                    "headline": "Idea Spark",
                    "duration": 4,
                    "transition": "fade",
                    "visual": "orbit",
                    "visual_kind": "idea",
                },
                {
                    "narration": "Three connected steps build the pipeline.",
                    "headline": "Workflow Steps",
                    "duration": 5,
                    "transition": "slide",
                    "visual": "grid",
                    "visual_kind": "workflow",
                    "style_recipe_id": 603,
                    "style_recipe_mode": "palette",
                    "style_review": {"palette": ["#0D3B66", "#FAF0CA", "#F4D35E", "#EE964B", "#F95738"]},
                },
                {
                    "narration": "Analytics charts prove real growth.",
                    "headline": "Growth Metrics",
                    "duration": 4,
                    "transition": "zoom",
                    "visual": "pulse",
                    "visual_kind": "analytics",
                },
                {
                    "narration": "Three dimensional cube spins in space.",
                    "headline": "3D Geometry",
                    "duration": 5,
                    "transition": "fade",
                    "visual": "cube3d",
                    "visual_kind": "auto",
                },
            ],
        }

        state = page.evaluate(
            """(d) => {
                window.StudioCreator.restore(d);
                window.StudioLivePreview.renderNow();
                return window.StudioLivePreview.getState();
            }""",
            doc,
        )
        self.assertEqual(state["sceneCount"], 4)
        self.assertEqual(len(state["clips"]), 4)
        self.assertAlmostEqual(state["totalDuration"], 18.0, delta=0.1)
        for idx, expected_dur in enumerate((4.0, 5.0, 4.0, 5.0)):
            self.assertGreaterEqual(state["clips"][idx]["duration"], expected_dur - 0.05)

        # Verify exact pacing mode distributes spare time up to target_seconds
        exact_state = page.evaluate(
            """(d) => {
                const copy = JSON.parse(JSON.stringify(d));
                copy.settings.pacing_mode = 'exact';
                copy.settings.target_seconds = 22;
                window.StudioCreator.restore(copy);
                window.StudioLivePreview.renderNow();
                const st = window.StudioLivePreview.getState();
                window.StudioCreator.restore(d);
                window.StudioLivePreview.renderNow();
                return st;
            }""",
            doc,
        )
        self.assertAlmostEqual(exact_state["totalDuration"], 22.0, delta=0.15)

        # Verify distinct non-blank rendering across all 4 scenes / visual_kinds
        scene_hashes = []
        scene_nonblack = []
        for idx, clip in enumerate(state["clips"]):
            mid_t = clip["start"] + clip["duration"] * 0.55
            cur = page.evaluate(
                """(t) => {
                    window.StudioLivePreview.seekToTime(t);
                    return window.StudioLivePreview.getState();
                }""",
                mid_t,
            )
            self.assertEqual(cur["sceneIndex"], idx)
            fp = self._canvas_fingerprint(page)
            self.assertGreater(fp["nonBlackRatio"], 0.15)
            scene_hashes.append(fp["hash"])
            scene_nonblack.append(fp["nonBlackRatio"])
        self.assertEqual(len(set(scene_hashes)), 4, "Each visual_kind scene must render distinct artwork")

        # Verify all 4 camera motion angles (sceneIdx % 4) evolve frames within each scene
        for idx, clip in enumerate(state["clips"]):
            page.evaluate("(t) => window.StudioLivePreview.seekToTime(t)", clip["start"] + 0.55)
            fp_early = self._canvas_fingerprint(page)
            page.evaluate("(t) => window.StudioLivePreview.seekToTime(t)", clip["start"] + clip["duration"] * 0.90)
            fp_late = self._canvas_fingerprint(page)
            self.assertNotEqual(fp_early["hash"], fp_late["hash"], f"Camera motion stagnant on scene {idx}")

        # Verify transitions (slide, zoom, fade) produce non-blank intermediate frames without dipping to black
        for idx in (1, 2, 3):
            clip = state["clips"][idx]
            page.evaluate("(t) => window.StudioLivePreview.seekToTime(t)", clip["start"] + 0.12)
            fp_trans = self._canvas_fingerprint(page)
            min_neighbor = min(scene_nonblack[idx - 1], scene_nonblack[idx])
            self.assertGreaterEqual(fp_trans["nonBlackRatio"], min_neighbor * 0.75)
            self.assertNotEqual(fp_trans["hash"], scene_hashes[idx])

        # Verify style_recipe_mode: 'palette' vs 'reference' changes scene 1 colors without leaking into scene 2
        page.evaluate("(t) => window.StudioLivePreview.seekToTime(t)", state["clips"][1]["start"] + 1.5)
        fp_palette = self._canvas_fingerprint(page)
        page.evaluate("(t) => window.StudioLivePreview.seekToTime(t)", state["clips"][2]["start"] + 1.5)
        fp_scene2_with_palette = self._canvas_fingerprint(page)
        page.evaluate(
            """() => {
                const d = window.StudioCreator.document();
                d.scenes[1].style_recipe_mode = 'reference';
                window.StudioCreator.restore(d);
                window.StudioLivePreview.seekToTime(window.StudioLivePreview.getState().clips[1].start + 1.5);
            }"""
        )
        fp_reference = self._canvas_fingerprint(page)
        self.assertNotEqual(fp_palette["hash"], fp_reference["hash"])
        page.evaluate("(t) => window.StudioLivePreview.seekToTime(t)", state["clips"][2]["start"] + 1.5)
        fp_scene2_with_reference = self._canvas_fingerprint(page)
        self.assertEqual(
            fp_scene2_with_palette["hash"],
            fp_scene2_with_reference["hash"],
            "Scene 1 style palette leaked into Scene 2",
        )

        # Verify style recipe prefetching (/api/style-library/505) + studio:style-recipe-loaded emission
        fetched_505 = []

        def handle_style_505(route):
            fetched_505.append(route.request.url)
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({
                    "id": 505,
                    "name": "Emerald Studio",
                    "palette": ["#064E3B", "#ECFDF5", "#34D399", "#10B981"],
                }),
            )

        page.route("**/api/style-library/505", handle_style_505)
        page.evaluate(
            """(d) => {
                const copy = JSON.parse(JSON.stringify(d));
                delete copy.scenes[1].style_review;
                copy.scenes[1].style_recipe_id = 505;
                copy.scenes[1].style_recipe_mode = 'palette';
                window.StudioCreator.restore(copy);
            }""",
            doc,
        )
        deadline = time.monotonic() + 5.0
        while not fetched_505 and time.monotonic() < deadline:
            page.wait_for_timeout(50)
        self.assertTrue(fetched_505, "live-preview.js did not prefetch /api/style-library/505")
        page.wait_for_timeout(120)
        page.evaluate(
            """() => {
                const clips = window.StudioLivePreview.getState().clips;
                window.StudioLivePreview.seekToTime(clips[1].start + 1.5);
                window.StudioLivePreview.renderNow();
            }"""
        )
        fp_prefetched = self._canvas_fingerprint(page)
        self.assertNotEqual(fp_prefetched["hash"], fp_reference["hash"])
        self.assertNotEqual(fp_prefetched["hash"], fp_palette["hash"])

        # Verify creator.js emits studio:style-recipe-loaded when restoring/applying inline style_review
        emitted_recipe_id = page.evaluate(
            """(d) => {
                let captured = null;
                const onLoaded = (e) => { captured = e.detail?.id ?? null; };
                window.addEventListener('studio:style-recipe-loaded', onLoaded);
                try {
                    window.StudioCreator.restore(d);
                } finally {
                    window.removeEventListener('studio:style-recipe-loaded', onLoaded);
                }
                return captured;
            }""",
            doc,
        )
        self.assertEqual(emitted_recipe_id, 603)

        # Verify caption modes: karaoke vs plain vs off
        page.click('[data-panel="captions"]')
        page.evaluate("(t) => window.StudioLivePreview.seekToTime(t)", state["clips"][0]["start"] + 1.0)
        page.select_option("#caption_mode", "karaoke")
        fp_karaoke = self._canvas_fingerprint(page)
        page.select_option("#caption_mode", "plain")
        fp_plain = self._canvas_fingerprint(page)
        page.select_option("#caption_mode", "off")
        fp_off = self._canvas_fingerprint(page)
        self.assertNotEqual(fp_karaoke["hash"], fp_off["hash"])
        self.assertNotEqual(fp_plain["hash"], fp_off["hash"])

        # Verify music mood reactivity, voice/music toggles, and muted equalizer state
        page.click('[data-panel="sound"]')
        page.select_option("#music_mood", "epic")
        page.evaluate("() => window.StudioLivePreview.renderNow()")
        fp_epic = self._canvas_fingerprint(page)
        page.select_option("#music_mood", "lofi")
        page.evaluate("() => window.StudioLivePreview.renderNow()")
        fp_lofi = self._canvas_fingerprint(page)
        page.select_option("#music_mood", "upbeat")
        page.evaluate("() => window.StudioLivePreview.renderNow()")
        fp_upbeat = self._canvas_fingerprint(page)
        page.evaluate(
            """() => {
                document.getElementById('voice_volume').value = '0';
                document.getElementById('voice_volume').dispatchEvent(new Event('input', { bubbles: true }));
                document.getElementById('music').checked = false;
                document.getElementById('music').dispatchEvent(new Event('change', { bubbles: true }));
                document.getElementById('music_volume').value = '0';
                document.getElementById('music_volume').dispatchEvent(new Event('input', { bubbles: true }));
                window.StudioLivePreview.renderNow();
            }"""
        )
        fp_muted = self._canvas_fingerprint(page)
        self.assertGreater(fp_epic["nonBlackRatio"], 0.15)
        self.assertGreater(fp_lofi["nonBlackRatio"], 0.15)
        self.assertGreater(fp_upbeat["nonBlackRatio"], 0.15)
        self.assertGreater(fp_muted["nonBlackRatio"], 0.15)
        self.assertNotEqual(fp_epic["hash"], fp_muted["hash"])

        self._assert_clean_logs(page_errors, console_errors)

    def test_imported_image_and_wan_clip_playback_and_fallbacks(self) -> None:
        asset_id = "a" * 32
        png_bytes = _png_fixture(160, 160, (220, 90, 45))
        asset = {
            "id": asset_id,
            "name": "Custom coral card.png",
            "kind": "image",
            "duration": 0.0,
            "width": 160,
            "height": 160,
            "sha256": "b" * 64,
            "bytes": len(png_bytes),
            "mime_type": "image/png",
            "has_audio": False,
        }

        missing_id = "c" * 32
        missing_asset = {
            "id": missing_id,
            "name": "Missing card.png",
            "kind": "image",
            "duration": 0.0,
            "width": 120,
            "height": 120,
            "sha256": "d" * 64,
            "bytes": 64,
            "mime_type": "image/png",
            "has_audio": False,
        }

        def handle_media_list(route):
            if route.request.method == "GET":
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps([asset, missing_asset]),
                )
            else:
                route.continue_()

        def handle_media_content(route):
            route.fulfill(status=200, content_type="image/png", body=png_bytes)

        page, page_errors, console_errors = self._open_studio(
            routes=[
                ("**/api/studio/media", handle_media_list),
                (f"**/media/{asset_id}/content", handle_media_content),
                (f"**/media/{missing_id}/content", lambda route: route.fulfill(status=404, body=b"Not Found")),
            ]
        )

        # Ensure library loaded mocked assets and initialize 3 authored scenes
        page.wait_for_function(
            "() => (window.StudioWorkbenchUI?.assets || []).length === 2",
            timeout=5000,
        )
        page.evaluate(
            """() => {
                const d = window.StudioCreator.document();
                d.settings.script = 'Scene zero image.\\nScene one wan clip.\\nScene two fallback.';
                d.scenes = [
                    { narration: 'Scene zero image.', duration: 4, transition: 'fade', visual: 'orbit' },
                    { narration: 'Scene one wan clip.', duration: 4, transition: 'slide', visual: 'grid' },
                    { narration: 'Scene two fallback.', duration: 4, transition: 'zoom', visual: 'pulse' },
                ];
                window.StudioCreator.restore(d);
                window.StudioLivePreview.seekToScene(0);
                window.StudioLivePreview.renderNow();
            }"""
        )
        fp_before_image = self._canvas_fingerprint(page)

        # Attach imported image to scene 0 and check cover vs contain
        page.evaluate(
            """(a) => {
                window.StudioCreator.useMedia(0, a);
            }""",
            asset,
        )
        page.wait_for_timeout(200)
        page.evaluate("() => window.StudioLivePreview.renderNow()")
        fp_cover = self._canvas_fingerprint(page)
        self.assertNotEqual(fp_before_image["hash"], fp_cover["hash"])

        page.evaluate(
            """() => {
                const d = window.StudioCreator.document();
                d.scenes[0].media_fit = 'contain';
                window.StudioCreator.restore(d);
                window.StudioLivePreview.seekToScene(0);
                window.StudioLivePreview.renderNow();
            }"""
        )
        fp_contain = self._canvas_fingerprint(page)
        self.assertNotEqual(fp_cover["hash"], fp_contain["hash"])

        # Create real WebM blob URL inside Chromium (no ffmpeg needed) and attach as Wan clip to scene 1
        webm_bytes = self._make_webm_bytes(page, "#22d3ee")
        self.assertGreater(len(webm_bytes), 100)
        wan_result = page.evaluate(
            """async (byteArr) => {
                const blob = new Blob([new Uint8Array(byteArr)], { type: 'video/webm' });
                const url = URL.createObjectURL(blob);
                window.StudioLivePreview.attachWanClip(1, url, 'scene_001.mp4');
                const doc = window.StudioCreator.document();
                window.StudioLivePreview.seekToScene(1);
                window.StudioLivePreview.setPlaying(true);
                await new Promise(r => setTimeout(r, 350));
                window.StudioLivePreview.setPlaying(false);
                const state = window.StudioLivePreview.getState();
                return {
                    hasWanUrlInDoc: 'wan_clip_url' in (doc.scenes[1] || {}),
                    sceneIndex: state.sceneIndex,
                    url,
                };
            }""",
            list(webm_bytes),
        )
        self.assertFalse(wan_result["hasWanUrlInDoc"], "Transient Wan clip must not pollute StudioCreator document")
        self.assertEqual(wan_result["sceneIndex"], 1)
        fp_wan = self._canvas_fingerprint(page)
        self.assertGreater(fp_wan["nonBlackRatio"], 0.15)

        # Assigning library asset on scene 1 overrides transient Wan clip cleanly
        page.evaluate(
            """(a) => {
                window.StudioCreator.useMedia(1, a);
                window.StudioLivePreview.seekToScene(1);
                window.StudioLivePreview.renderNow();
            }""",
            asset,
        )
        page.wait_for_timeout(150)
        fp_after_override = self._canvas_fingerprint(page)
        self.assertGreater(fp_after_override["nonBlackRatio"], 0.15)

        # Assigning an unreachable/404 imported asset falls back to vector art + badge without throwing
        page.evaluate(
            """() => {
                window.StudioLivePreview.seekToScene(2);
                window.StudioLivePreview.renderNow();
            }"""
        )
        fp_scene2_plain = self._canvas_fingerprint(page)
        page.evaluate(
            """(a) => {
                window.StudioCreator.useMedia(2, a);
                window.StudioLivePreview.seekToScene(2);
            }""",
            missing_asset,
        )
        page.wait_for_timeout(250)
        page.evaluate("() => window.StudioLivePreview.renderNow()")
        fp_missing_asset = self._canvas_fingerprint(page)
        self.assertGreater(fp_missing_asset["nonBlackRatio"], 0.15)
        self.assertNotEqual(fp_missing_asset["hash"], fp_scene2_plain["hash"])

        # Attaching an unreachable Wan URL falls back cleanly without uncaught errors
        page.evaluate(
            """() => {
                window.StudioLivePreview.attachWanClip(2, window.location.origin + '/missing-wan.mp4', 'missing.mp4');
                window.StudioLivePreview.seekToScene(2);
                window.StudioLivePreview.renderNow();
            }"""
        )
        page.wait_for_timeout(200)
        fp_fallback = self._canvas_fingerprint(page)
        self.assertGreater(fp_fallback["nonBlackRatio"], 0.15)

        # studio:scenes-mutated reset clears transient Wan clips without errors
        page.evaluate(
            """() => {
                window.dispatchEvent(new CustomEvent('studio:scenes-mutated', { detail: { type: 'reset' } }));
                window.StudioLivePreview.renderNow();
            }"""
        )
        self._assert_clean_logs(page_errors, console_errors, allow_404_console=True)

    def test_wan_cross_origin_playback_ai_chat_preview_in_scene_and_generate_reset(self) -> None:
        wan = _WanServerHarness()
        wan.start()
        self.addCleanup(wan.cleanup)

        page, page_errors, console_errors = self._open_studio()
        webm_shot_0 = self._make_webm_bytes(page, "#22d3ee")
        webm_shot_1 = self._make_webm_bytes(page, "#f472b6")
        (wan.output_dir / "wan_shot_0.webm").write_bytes(webm_shot_0)
        (wan.output_dir / "wan_shot_1.webm").write_bytes(webm_shot_1)

        page.evaluate(
            """() => {
                const d = window.StudioCreator.document();
                d.settings.script = 'First neon shot.\\nSecond ocean shot.';
                d.scenes = [
                    { narration: 'First neon shot.', duration: 4, transition: 'fade', visual: 'orbit' },
                    { narration: 'Second ocean shot.', duration: 4, transition: 'slide', visual: 'grid' },
                ];
                window.StudioCreator.restore(d);
            }"""
        )
        page.wait_for_timeout(100)

        # 1. Direct cross-origin Wan clip playback via _WanServerHarness (CSP + CORS + no canvas taint)
        cross_url_0 = f"{wan.origin}/videos/wan_shot_0.webm"
        page.evaluate(
            """async (url) => {
                window.StudioLivePreview.attachWanClip(0, url, 'wan_shot_0.webm');
                window.StudioLivePreview.seekToScene(0);
                window.StudioLivePreview.setPlaying(true);
                await new Promise(r => setTimeout(r, 350));
                window.StudioLivePreview.setPlaying(false);
                window.StudioLivePreview.renderNow();
            }""",
            cross_url_0,
        )
        fp_cross = self._canvas_fingerprint(page)
        self.assertGreater(fp_cross["nonBlackRatio"], 0.15)

        # 2. ai-chat.js cross-origin <video>, multi-prompt Wan queueing, auto-attach, and "Preview in Scene"
        chat_calls = []

        def handle_auto_detect(route):
            body = json.loads(route.request.post_data or "{}")
            if "wan" in (body.get("base_url") or "") or str(wan.port) in (body.get("base_url") or ""):
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps({
                        "kind": "video",
                        "base_url": wan.origin,
                        "selected_model": "Wan 2.2",
                        "gpus": 2,
                        "ready": True,
                    }),
                )
            else:
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps({
                        "kind": "llm",
                        "adapter": "openai",
                        "base_url": "http://127.0.0.1:11434",
                        "models": ["llama3.2"],
                        "selected_model": "llama3.2",
                        "message": "Connected mock LLM",
                    }),
                )

        def handle_director_chat(route):
            body = json.loads(route.request.post_data or "{}")
            chat_calls.append(body)
            if body.get("adapter") == "wan":
                idx = sum(1 for c in chat_calls if c.get("adapter") == "wan") - 1
                fname = f"wan_shot_{min(idx, 1)}.webm"
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps({
                        "reply": "Queued",
                        "video_job": {"filename": fname, "server_url": wan.origin},
                    }),
                )
            else:
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps({
                        "reply": "Prepared two Wan 2.2 shots.",
                        "edits": {"wan_prompts": ["Neon rooftop shot", "Ocean drone shot"]},
                    }),
                )

        def handle_wan_status(route):
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({
                    "ok": True,
                    "ready": True,
                    "gpus": 2,
                    "model": "Wan 2.2",
                    "server_url": wan.origin,
                    "jobs": [
                        {"filename": "wan_shot_0.webm", "status": "done", "url": "/videos/wan_shot_0.webm"},
                        {"filename": "wan_shot_1.webm", "status": "done", "url": "/videos/wan_shot_1.webm"},
                    ],
                }),
            )

        page.route("**/api/models/auto-detect", handle_auto_detect)
        page.route("**/api/director/chat", handle_director_chat)
        page.route("**/api/wan/status*", handle_wan_status)

        page.click("#ai-settings-toggle")
        page.fill("#ai-custom-url", "http://127.0.0.1:11434")
        page.click("#ai-detect-btn")
        page.wait_for_function("() => (document.getElementById('ai-conn-badge')?.textContent || '').includes('llama3.2')", timeout=5000)

        page.fill("#ai-wan-url", wan.origin)
        page.click("#ai-wan-connect-btn")
        page.wait_for_function("() => (document.getElementById('ai-wan-badge')?.textContent || '').includes('GPU Ready')", timeout=5000)

        page.fill("#ai-chat-input", "Generate Wan prompts")
        page.click("#ai-chat-send")
        page.locator("button.ai-apply-btn:has-text('Wan (2)')").wait_for(state="visible", timeout=5000)
        page.locator("button.ai-apply-btn:has-text('Wan (2)')").click()

        # Wait for both chat <video> previews and "Preview in Scene" buttons after pollWanJob resolves
        page.wait_for_function(
            "() => document.querySelectorAll('#ai-chat-log .ai-job-live video').length === 2",
            timeout=10000,
        )
        chat_video_info = page.evaluate(
            """() => {
                const vids = [...document.querySelectorAll('#ai-chat-log .ai-job-live video')];
                const btns = [...document.querySelectorAll('#ai-chat-log .ai-job-live button')]
                    .filter(b => /Preview in Scene/i.test(b.textContent || ''));
                return {
                    count: vids.length,
                    crossOrigins: vids.map(v => v.crossOrigin),
                    errors: vids.map(v => v.error ? v.error.code : null),
                    previewBtnCount: btns.length,
                };
            }"""
        )
        self.assertEqual(chat_video_info["count"], 2)
        self.assertEqual(chat_video_info["crossOrigins"], ["anonymous", "anonymous"])
        self.assertEqual(chat_video_info["errors"], [None, None])
        self.assertEqual(chat_video_info["previewBtnCount"], 2)

        # Select scene 1 and click "Preview in Scene" on the first Wan card -> seeks & attaches cleanly
        page.click('#wb-tracks .wb-clip-visual[data-scene="1"]')
        page.locator("#ai-chat-log .ai-job-live button:has-text('Preview in Scene')").first.click()
        page.wait_for_timeout(150)
        self.assertEqual(page.evaluate("() => window.StudioLivePreview.getState().sceneIndex"), 1)
        fp_preview_btn = self._canvas_fingerprint(page)
        self.assertGreater(fp_preview_btn["nonBlackRatio"], 0.15)

        # 3. creator.js generatePlan() emits studio:scenes-mutated with type === 'reset'
        page.evaluate(
            """() => {
                window.__sceneMutations = [];
                window.addEventListener('studio:scenes-mutated', (e) => {
                    window.__sceneMutations.push(e.detail?.type || null);
                });
            }"""
        )
        page.click(".wb-classic-director > summary")
        page.fill("#topic", "Solar Energy Microgrids")
        page.click("#generate")
        page.wait_for_function(
            "() => Array.isArray(window.__sceneMutations) && window.__sceneMutations.includes('reset')",
            timeout=8000,
        )

        self._assert_clean_logs(page_errors, console_errors)

    def test_bidirectional_timeline_and_scene_sync_and_mode_toggle(self) -> None:
        page, page_errors, console_errors = self._open_studio()

        # 1. Untimed mode bidirectional sync
        page.evaluate(
            """() => {
                const d = window.StudioCreator.document();
                d.settings.script = 'First scene opens strong.\\nSecond scene builds momentum.\\nThird scene closes cleanly.';
                d.scenes = [
                    { narration: 'First scene opens strong.', duration: 0, transition: 'fade', visual: 'orbit' },
                    { narration: 'Second scene builds momentum.', duration: 0, transition: 'slide', visual: 'grid' },
                    { narration: 'Third scene closes cleanly.', duration: 0, transition: 'zoom', visual: 'pulse' },
                ];
                window.StudioCreator.restore(d);
            }"""
        )
        page.wait_for_timeout(120)

        # Clicking timeline visual clip 2 syncs Live Preview to scene 2
        page.click('#wb-tracks .wb-clip-visual[data-scene="2"]')
        state = page.evaluate("() => window.StudioLivePreview.getState()")
        self.assertEqual(state["sceneIndex"], 2)
        self.assertIn("Scene 3 of 3", page.text_content("#wb-selected-scene") or "")

        # Prev / Next stage buttons step scenes and keep timeline selection synced
        page.click("#wb-live-prev-btn")
        state = page.evaluate("() => window.StudioLivePreview.getState()")
        self.assertEqual(state["sceneIndex"], 1)
        self.assertIn("Scene 2 of 3", page.text_content("#wb-selected-scene") or "")
        selected_clip = page.get_attribute('#wb-tracks .wb-clip-visual[data-scene="1"]', "class") or ""
        self.assertIn("selected", selected_clip)

        page.click("#wb-live-next-btn")
        state = page.evaluate("() => window.StudioLivePreview.getState()")
        self.assertEqual(state["sceneIndex"], 2)

        # Play via #wb-play advances elapsed, #wb-playhead, #wb-time, and .playing-scene highlight
        page.evaluate("() => window.StudioLivePreview.seekToTime(0)")
        page.click("#wb-play")
        page.wait_for_timeout(400)
        mid_play = page.evaluate(
            """() => ({
                state: window.StudioLivePreview.getState(),
                playheadHidden: document.getElementById('wb-playhead').hidden,
                playheadLeft: document.getElementById('wb-playhead').style.left,
                wbTime: document.getElementById('wb-time').textContent,
                playingClips: document.querySelectorAll('#wb-tracks .playing-scene').length,
            })"""
        )
        self.assertTrue(mid_play["state"]["playing"])
        self.assertGreater(mid_play["state"]["elapsed"], 0.1)
        self.assertFalse(mid_play["playheadHidden"])
        self.assertNotEqual(mid_play["playheadLeft"], "")
        self.assertNotIn("0:00.0 / 0:00", mid_play["wbTime"])
        self.assertGreaterEqual(mid_play["playingClips"], 1)

        # Toggle pause via #wb-live-play-btn
        page.click("#wb-live-play-btn")
        self.assertFalse(page.evaluate("() => window.StudioLivePreview.getState().playing"))

        # Open Scenes panel and scrub #wb-ruler / #wb-live-scrub without stealing focus to #editor-scene-*
        page.click('[data-panel="scenes"]')
        scrub_check = page.evaluate(
            """() => {
                const scrub = document.getElementById('wb-live-scrub');
                scrub.focus();
                scrub.value = '850';
                scrub.dispatchEvent(new Event('input', { bubbles: true }));
                scrub.dispatchEvent(new Event('change', { bubbles: true }));
                return {
                    activeId: document.activeElement ? document.activeElement.id : '',
                    sceneIndex: window.StudioLivePreview.getState().sceneIndex,
                };
            }"""
        )
        self.assertEqual(scrub_check["activeId"], "wb-live-scrub")
        self.assertEqual(scrub_check["sceneIndex"], 2)

        # Drag/click #wb-ruler in untimed mode (near 15% -> scene 0) and pointer drag to ~60%
        ruler_box = page.locator("#wb-ruler .wb-ruler-markers").bounding_box()
        self.assertIsNotNone(ruler_box)
        page.mouse.click(ruler_box["x"] + ruler_box["width"] * 0.15, ruler_box["y"] + ruler_box["height"] / 2)
        self.assertEqual(page.evaluate("() => window.StudioLivePreview.getState().sceneIndex"), 0)

        # 2. Switch back to Script panel, prepare script -> estimated plan -> #wb-ruler click & pointer drag update playhead/time
        page.click('[data-panel="script"]')
        page.click("#prepare")
        page.wait_for_function(
            "() => (document.getElementById('wb-timing-label')?.textContent || '').toLowerCase().includes('estimated')",
            timeout=8000,
        )
        ruler_box = page.evaluate(
            """() => {
                const ruler = document.getElementById('wb-ruler');
                const markers = ruler?.querySelector('.wb-ruler-markers') || ruler;
                const rr = ruler.getBoundingClientRect();
                const mr = markers.getBoundingClientRect();
                return { x: mr.left, width: mr.width, y: rr.top, height: rr.height };
            }"""
        )
        self.assertGreater(ruler_box["width"], 50)
        self.assertGreater(ruler_box["height"], 10)
        page.mouse.click(ruler_box["x"] + ruler_box["width"] * 0.80, ruler_box["y"] + ruler_box["height"] / 2)
        est_state = page.evaluate("() => window.StudioLivePreview.getState()")
        self.assertGreater(est_state["elapsed"], est_state["totalDuration"] * 0.65)
        self.assertEqual(est_state["sceneIndex"], 2)

        ry = ruler_box["y"] + ruler_box["height"] / 2
        page.mouse.move(ruler_box["x"] + ruler_box["width"] * 0.80, ry)
        page.mouse.down()
        page.mouse.move(ruler_box["x"] + ruler_box["width"] * 0.45, ry, steps=5)
        page.mouse.up()
        drag_state = page.evaluate("() => window.StudioLivePreview.getState()")
        self.assertLess(drag_state["elapsed"], est_state["elapsed"])
        self.assertAlmostEqual(drag_state["elapsed"], drag_state["totalDuration"] * 0.45, delta=drag_state["totalDuration"] * 0.15)

        # Draft/copy receive() with a different aspect_ratio updates #wb-preview-spec and #wb-render-dims without manual change event
        page.evaluate(
            """() => {
                const snap = window.StudioCreator.document();
                snap.settings.aspect_ratio = '16:9';
                window.StudioCreator.restore(snap);
            }"""
        )
        page.wait_for_timeout(80)
        self.assertIn("16:9", page.text_content("#wb-preview-spec") or "")
        self.assertIn("1920", page.text_content("#wb-render-dims") or "")
        self.assertIn("1080", page.text_content("#wb-render-dims") or "")

        # 3. Mode toggle (#wb-preview-mode-toggle) between rendered MP4 and Live Canvas across refresh poll
        webm_bytes = self._make_webm_bytes(page, "#a78bfa")
        ready_project_id = "f" * 32
        ready_project = {
            "id": ready_project_id,
            "title": "Rendered Project",
            "status": "ready",
            "style": "cinematic",
            "transition": "fade",
            "aspect_ratio": "9:16",
            "target_seconds": 9,
            "pacing_mode": "exact",
            "duration": 9.0,
            "actual_durations": [3.0, 3.0, 3.0],
            "actual_frames": 270,
            "scenes": [
                "First scene opens strong.",
                "Second scene builds momentum.",
                "Third scene closes cleanly.",
            ],
            "storyboard": [
                {"narration": "First scene opens strong.", "duration": 3, "transition": "fade", "visual": "orbit"},
                {"narration": "Second scene builds momentum.", "duration": 3, "transition": "slide", "visual": "grid"},
                {"narration": "Third scene closes cleanly.", "duration": 3, "transition": "zoom", "visual": "pulse"},
            ],
        }
        page.route(
            "**/api/projects",
            lambda route: route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps([ready_project]),
            )
            if route.request.method == "GET"
            else route.continue_(),
        )
        page.route(
            f"**/projects/{ready_project_id}/video.mp4",
            lambda route: route.fulfill(
                status=200,
                content_type="video/webm",
                body=webm_bytes,
            ),
        )

        page.evaluate(
            """async (pid) => {
                await window.StudioCreator.refresh();
                window.StudioCreator.viewProject(pid);
            }""",
            ready_project_id,
        )
        page.wait_for_function(
            "() => !document.getElementById('v').hidden && !document.getElementById('wb-preview-mode-toggle').hidden",
            timeout=5000,
        )

        # Toggle to Live Canvas Preview
        page.click("#wb-preview-mode-toggle")
        after_toggle = page.evaluate(
            """() => ({
                videoHidden: document.getElementById('v').hidden,
                liveHidden: document.getElementById('wb-live-stage-wrap').hidden,
                mode: window.StudioLivePreview.getState().mode,
            })"""
        )
        self.assertTrue(after_toggle["videoHidden"])
        self.assertFalse(after_toggle["liveHidden"])
        self.assertEqual(after_toggle["mode"], "live")

        # Simulate background 5s refresh poll -> live mode must survive
        page.evaluate("async () => { await window.StudioCreator.refresh(); }")
        after_poll = page.evaluate(
            """() => ({
                videoHidden: document.getElementById('v').hidden,
                liveHidden: document.getElementById('wb-live-stage-wrap').hidden,
                mode: window.StudioLivePreview.getState().mode,
            })"""
        )
        self.assertTrue(after_poll["videoHidden"])
        self.assertFalse(after_poll["liveHidden"])
        self.assertEqual(after_poll["mode"], "live")

        # Toggle back to Rendered Video
        page.click("#wb-preview-mode-toggle")
        self.assertFalse(page.evaluate("() => document.getElementById('v').hidden"))
        self.assertEqual(page.evaluate("() => window.StudioLivePreview.getState().mode"), "render")

        self._assert_clean_logs(page_errors, console_errors)


if __name__ == "__main__":
    unittest.main()
