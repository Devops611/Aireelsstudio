#!/usr/bin/env python3
"""Lightweight FastAPI/stdlib HTTP server for Wan 2.2 (5B or A14B) on Kaggle GPU.

Exposes a simple browser UI + JSON API designed to sit behind a Cloudflare
Quick Tunnel (``cloudflared tunnel --url http://127.0.0.1:8090``):

- ``GET /``               Dark-mode web UI to submit prompts, track jobs, and download MP4s
- ``GET /health``         GPU & model readiness status JSON
- ``GET /jobs``           List generated/queued video jobs
- ``POST /generate``      Queue a video generation job (JSON: prompt, width, height, num_frames, steps)
- ``GET /videos/<name>``  Download a generated MP4 file

Every generated clip is saved directly to ``--output-dir`` (default
``/kaggle/working/scene_clips``) as ``scene_001.mp4``, ``scene_002.mp4``, ...,
so AI Reels Studio can immediately composite them with voiceover, music & captions.
"""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import queue
import re
import threading
import time
import urllib.parse
import uuid

_UI_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Wan 2.2 Video Server — AI Reels Studio</title>
<style>
  body { margin:0; font-family:Inter,system-ui,sans-serif; background:#0b0e14; color:#eef2f7; padding:24px; }
  .wrap { max-width:860px; margin:0 auto; }
  .card { background:#131824; border:1px solid #232c40; border-radius:14px; padding:20px; margin-bottom:18px; }
  h1 { margin:0 0 6px; font-size:22px; }
  p.sub { margin:0; color:#8fa0bf; font-size:13px; }
  label { display:block; font-size:12px; color:#9eb0cf; margin:12px 0 4px; }
  textarea, input, select {
    width:100%; box-sizing:border-box; background:#0c1018; color:#eef2f7;
    border:1px solid #2b354d; border-radius:8px; padding:10px; font-size:14px;
  }
  .row { display:grid; grid-template-columns:repeat(4,1fr); gap:10px; }
  button {
    margin-top:14px; background:linear-gradient(135deg,#22d3ee,#3b82f6); color:#04101d;
    border:0; border-radius:10px; padding:11px 18px; font-weight:700; cursor:pointer; font-size:14px;
  }
  button:disabled { opacity:.5; cursor:wait; }
  .job { border-top:1px solid #20283a; padding:12px 0; display:flex; justify-content:space-between; gap:12px; align-items:center; flex-wrap:wrap; }
  .badge { font-size:11px; padding:3px 8px; border-radius:999px; background:#1e293b; color:#93c5fd; }
  .badge.done { background:#052e16; color:#86efac; }
  .badge.error { background:#450a0a; color:#fca5a5; }
  a.dl { color:#22d3ee; text-decoration:none; font-weight:600; font-size:13px; }
  video { max-width:220px; border-radius:8px; border:1px solid #232c40; margin-top:8px; }
</style>
</head>
<body>
<div class="wrap">
  <div class="card">
    <h1>Wan 2.2 Video Server</h1>
    <p class="sub" id="status">Checking GPU &amp; model status...</p>
  </div>
  <div class="card">
    <label>Visual Prompt</label>
    <textarea id="prompt" rows="3" placeholder="A cinematic shot of a futuristic neon AI studio desk, smooth camera push in, photorealistic, 4k"></textarea>
    <div class="row">
      <div><label>Width</label><input id="width" type="number" value="480"></div>
      <div><label>Height</label><input id="height" type="number" value="832"></div>
      <div><label>Frames</label><input id="frames" type="number" value="49"></div>
      <div><label>Steps</label><input id="steps" type="number" value="30"></div>
    </div>
    <button id="go" onclick="submitJob()">Generate Video</button>
  </div>
  <div class="card">
    <h2 style="margin:0 0 8px;font-size:16px">Jobs &amp; Downloads</h2>
    <div id="jobs">Loading...</div>
  </div>
</div>
<script>
async function refresh() {
  const h = await fetch('/health').then(r=>r.json());
  document.getElementById('status').textContent =
    `Model: ${h.model} | GPUs: ${h.gpus} | Strategy: ${h.strategy} | Ready: ${h.ready ? 'YES' : 'loading...'} | Clips dir: ${h.output_dir}`;
  const jobs = await fetch('/jobs').then(r=>r.json());
  const box = document.getElementById('jobs');
  if (!jobs.length) { box.innerHTML = '<p class="sub">No jobs yet.</p>'; return; }
  box.innerHTML = jobs.map(j => `
    <div class="job">
      <div style="flex:1;min-width:220px">
        <span class="badge ${j.status}">${j.status}</span>
        <strong style="margin-left:6px;font-size:13px">${j.filename || j.id}</strong>
        <div class="sub" style="margin-top:4px">${j.prompt}</div>
        ${j.error ? `<div style="color:#fca5a5;font-size:12px;margin-top:4px">${j.error}</div>` : ''}
        ${j.url ? `<video src="${j.url}" controls></video>` : ''}
      </div>
      ${j.url ? `<a class="dl" href="${j.url}" download>Download MP4</a>` : ''}
    </div>
  `).join('');
}
async function submitJob() {
  const btn = document.getElementById('go');
  const prompt = document.getElementById('prompt').value.trim();
  if (!prompt) return;
  btn.disabled = true;
  try {
    await fetch('/generate', {
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body: JSON.stringify({
        prompt,
        width: +document.getElementById('width').value || 480,
        height: +document.getElementById('height').value || 832,
        num_frames: +document.getElementById('frames').value || 49,
        steps: +document.getElementById('steps').value || 30,
      })
    });
    document.getElementById('prompt').value = '';
    await refresh();
  } finally {
    btn.disabled = false;
  }
}
refresh();
setInterval(refresh, 4000);
</script>
</body>
</html>
"""


class WanServerState:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.output_dir = args.output_dir.resolve()
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.jobs: list[dict] = []
        self.lock = threading.Lock()
        self.work_queue: queue.Queue[dict] = queue.Queue()
        self.pipe = None
        self.torch = None
        self.export_to_video = None
        self.ready = False
        self.gpu_count = 0
        self.strategy = args.offload
        self.next_index = self._scan_next_index()
        self.load_error = ""

    def _scan_next_index(self) -> int:
        highest = 0
        for p in self.output_dir.glob("scene_*.mp4"):
            stem = p.stem.replace("scene_", "")
            if stem.isdigit():
                highest = max(highest, int(stem))
        return highest + 1

    def load_model(self) -> None:
        import torch
        from diffusers import WanPipeline
        from diffusers.utils import export_to_video

        self.torch = torch
        self.export_to_video = export_to_video
        self.gpu_count = torch.cuda.device_count() if torch.cuda.is_available() else 0

        if self.args.dtype == "auto":
            use_bf16 = torch.cuda.is_available() and torch.cuda.get_device_capability(0)[0] >= 8
            torch_dtype = torch.bfloat16 if use_bf16 else torch.float16
        else:
            torch_dtype = torch.bfloat16 if self.args.dtype == "bf16" else torch.float16

        strategy = self.args.offload
        if strategy == "auto":
            strategy = "balanced" if self.gpu_count >= 2 else "sequential"
        self.strategy = strategy

        print(
            f"[wan-server] Loading {self.args.model} "
            f"(gpus={self.gpu_count}, dtype={torch_dtype}, strategy={strategy})",
            flush=True,
        )
        if strategy == "balanced" and self.gpu_count >= 2:
            try:
                pipe = WanPipeline.from_pretrained(
                    self.args.model,
                    torch_dtype=torch_dtype,
                    device_map="balanced",
                )
            except Exception as exc:
                print(
                    f"[wan-server] balanced device_map failed ({exc}); "
                    "falling back to sequential CPU offload.",
                    flush=True,
                )
                self.strategy = "sequential"
                pipe = WanPipeline.from_pretrained(self.args.model, torch_dtype=torch_dtype)
                pipe.enable_sequential_cpu_offload()
        else:
            pipe = WanPipeline.from_pretrained(self.args.model, torch_dtype=torch_dtype)
            if strategy == "sequential":
                pipe.enable_sequential_cpu_offload()
            elif strategy == "model":
                pipe.enable_model_cpu_offload()
            elif self.gpu_count >= 1:
                pipe.to("cuda")

        if hasattr(pipe, "vae") and hasattr(pipe.vae, "enable_tiling"):
            pipe.vae.enable_tiling()

        self.pipe = pipe
        self.ready = True
        print("[wan-server] Model ready!", flush=True)

    def enqueue(self, payload: dict) -> dict:
        prompt = str(payload.get("prompt", "")).strip()
        if not prompt:
            raise ValueError("Prompt is required")
        with self.lock:
            filename = f"scene_{self.next_index:03d}.mp4"
            self.next_index += 1
            job = {
                "id": uuid.uuid4().hex[:8],
                "filename": filename,
                "prompt": prompt,
                "negative_prompt": str(payload.get("negative_prompt") or self.args.negative_prompt),
                "width": max(256, min(1280, int(payload.get("width", self.args.width)))),
                "height": max(256, min(1280, int(payload.get("height", self.args.height)))),
                "num_frames": max(9, min(161, int(payload.get("num_frames", self.args.num_frames)))),
                "steps": max(1, min(100, int(payload.get("steps", self.args.steps)))),
                "fps": max(8, min(30, int(payload.get("fps", self.args.fps)))),
                "guidance_scale": float(payload.get("guidance_scale", self.args.guidance_scale)),
                "status": "queued",
                "url": "",
                "error": "",
                "created_at": time.time(),
            }
            self.jobs.insert(0, job)
        self.work_queue.put(job)
        return job

    def worker_loop(self) -> None:
        while True:
            job = self.work_queue.get()
            if not self.ready:
                job["status"] = "error"
                job["error"] = self.load_error or "Model is still loading"
                continue
            job["status"] = "running"
            try:
                out_path = self.output_dir / job["filename"]
                gen = self.torch.Generator(device="cpu").manual_seed(int(job["created_at"]))
                output = self.pipe(
                    prompt=job["prompt"],
                    negative_prompt=job["negative_prompt"],
                    width=job["width"],
                    height=job["height"],
                    num_frames=job["num_frames"],
                    num_inference_steps=job["steps"],
                    guidance_scale=job["guidance_scale"],
                    generator=gen,
                )
                self.export_to_video(output.frames[0], str(out_path), fps=job["fps"])
                job["status"] = "done"
                job["url"] = f"/videos/{job['filename']}"
            except Exception as exc:
                job["status"] = "error"
                job["error"] = str(exc)


def make_handler(state: WanServerState):
    class Handler(BaseHTTPRequestHandler):
        def end_headers(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, HEAD, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Range")
            self.send_header("Access-Control-Expose-Headers", "Content-Range, Content-Length, Accept-Ranges")
            super().end_headers()

        def _send_json(self, code: int, obj) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(raw)

        def _send_416(self, size: int) -> None:
            self.send_response(416)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Vary", "Origin")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _serve_video(self, raw_name: str) -> None:
            if not raw_name or "\x00" in raw_name or "/" in raw_name or "\\" in raw_name or raw_name in (".", ".."):
                self._send_json(404, {"error": "Video not found"})
                return
            candidate = state.output_dir / raw_name
            if candidate.is_symlink():
                self._send_json(404, {"error": "Video not found"})
                return
            target = candidate.resolve()
            if target.parent != state.output_dir or not target.is_file():
                self._send_json(404, {"error": "Video not found"})
                return

            mime = mimetypes.guess_type(target.name)[0] or "video/mp4"
            size = target.stat().st_size
            start, end, code = 0, size - 1, 200
            byte_range = (self.headers.get("Range") or "").strip()
            if byte_range:
                match = re.fullmatch(r"bytes=(\d*)-(\d*)", byte_range)
                if not match or not (match[1] or match[2]) or size == 0:
                    self._send_416(size)
                    return
                if match[1]:
                    start = int(match[1])
                    end = min(int(match[2]) if match[2] else size - 1, size - 1)
                else:
                    suffix = int(match[2])
                    if suffix <= 0:
                        self._send_416(size)
                        return
                    start = max(0, size - suffix)
                    end = size - 1
                if start > end or start >= size:
                    self._send_416(size)
                    return
                code = 206

            length = max(0, end - start + 1) if size > 0 else 0
            self.send_response(code)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Disposition", f'attachment; filename="{target.name}"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("Vary", "Origin")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            if code == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            if self.command != "HEAD" and length > 0:
                with target.open("rb") as f:
                    f.seek(start)
                    remaining = length
                    while remaining > 0:
                        chunk = f.read(min(1024 * 1024, remaining))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)

        def _handle_read(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/":
                raw = _UI_HTML.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(raw)
                return
            if parsed.path == "/health":
                self._send_json(200, {
                    "ok": True,
                    "ready": state.ready,
                    "model": state.args.model,
                    "gpus": state.gpu_count,
                    "strategy": state.strategy,
                    "output_dir": str(state.output_dir),
                    "error": state.load_error,
                })
                return
            if parsed.path == "/jobs":
                with state.lock:
                    self._send_json(200, list(state.jobs))
                return
            if parsed.path.startswith("/videos/"):
                raw_name = urllib.parse.unquote(parsed.path.removeprefix("/videos/"))
                self._serve_video(raw_name)
                return
            self._send_json(404, {"error": "Not found"})

        def do_OPTIONS(self) -> None:
            self.send_response(204)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Vary", "Origin")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:
            self._handle_read()

        def do_HEAD(self) -> None:
            self._handle_read()

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/generate":
                self._send_json(404, {"error": "Not found"})
                return
            try:
                length = max(0, int(self.headers.get("Content-Length", "0") or 0))
                raw = self.rfile.read(min(length, 64 * 1024))
                payload = json.loads(raw.decode("utf-8"))
                job = state.enqueue(payload)
                self._send_json(202, job)
            except Exception as exc:
                self._send_json(400, {"error": str(exc)})

        def log_message(self, fmt: str, *args) -> None:
            return

    return Handler


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--model",
        default="Wan-AI/Wan2.2-TI2V-5B-Diffusers",
        help="Hugging Face Diffusers ID (e.g. Wan-AI/Wan2.2-TI2V-5B-Diffusers or Wan-AI/Wan2.2-T2V-A14B-Diffusers).",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument("--width", type=int, default=480)
    parser.add_argument("--height", type=int, default=832)
    parser.add_argument("--num-frames", type=int, default=49)
    parser.add_argument("--steps", type=int, default=30)
    parser.add_argument("--fps", type=int, default=16)
    parser.add_argument("--guidance-scale", type=float, default=5.0)
    parser.add_argument("--dtype", default="auto", choices=["auto", "fp16", "bf16"])
    parser.add_argument("--offload", default="auto", choices=["auto", "balanced", "sequential", "model", "none"])
    parser.add_argument(
        "--negative-prompt",
        default="low quality, blurry, watermark, text, distorted, flickering, static frame",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("/kaggle/working/scene_clips")
        if Path("/kaggle/working").is_dir()
        else Path("./scene_clips"),
    )
    parser.add_argument("--no-load", action="store_true", help="Start HTTP server without loading model (smoke test).")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    state = WanServerState(args)

    def _boot_model() -> None:
        if args.no_load:
            return
        try:
            state.load_model()
        except Exception as exc:
            state.load_error = str(exc)
            print(f"[wan-server] FAILED to load model: {exc}", flush=True)

    threading.Thread(target=_boot_model, daemon=True).start()
    threading.Thread(target=state.worker_loop, daemon=True).start()

    server = ThreadingHTTPServer((args.host, args.port), make_handler(state))
    print(f"[wan-server] Listening on http://{args.host}:{args.port} -> clips: {state.output_dir}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
