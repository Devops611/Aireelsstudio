#!/usr/bin/env python3
"""One-command Kaggle T4 x2 launcher for AI Reels Studio + Wan 2.2 + Cloudflare.

Usage inside Kaggle notebook:
    !python3 scripts/start_kaggle_all.py

Fast Studio-only restart (keeps Wan 2.2 GPU model loaded in memory!):
    !python3 scripts/start_kaggle_all.py --restart-studio
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
import time

SOURCE_ROOT = Path(__file__).resolve().parents[1]
CF_BIN = Path("/usr/local/bin/cloudflared")
CF_STUDIO_LOG = Path("/tmp/cf_studio.log")
CF_WAN_LOG = Path("/tmp/cf_wan.log")
STUDIO_LOG = Path("/tmp/studio.log")
WAN_LOG = Path("/tmp/wan_server.log")

SECRET_KEYS = (
    "GEMINI_API_KEY",
    "OPENROUTER_API_KEY",
    "OPENAI_API_KEY",
    "GROQ_API_KEY",
    "YOUTUBE_CLIENT_ID",
    "YOUTUBE_CLIENT_SECRET",
    "SOCIAL_TOKEN_KEY",
)


def load_kaggle_secrets() -> list[str]:
    loaded: list[str] = []
    try:
        from kaggle_secrets import UserSecretsClient
        client = UserSecretsClient()
    except Exception:
        return loaded
    for name in SECRET_KEYS:
        try:
            value = client.get_secret(name)
            if value and str(value).strip():
                os.environ[name] = str(value).strip()
                loaded.append(name)
        except Exception:
            continue
    return loaded


def ensure_tunnel(port: int, log_path: Path) -> str:
    if log_path.exists():
        existing = re.search(
            r"https://[a-z0-9-]+\.trycloudflare\.com",
            log_path.read_text(errors="ignore"),
        )
        if existing:
            return existing.group(0)
    log_file = log_path.open("w")
    subprocess.Popen(
        ["cloudflared", "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"],
        stdin=subprocess.DEVNULL,
        stdout=log_file,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        close_fds=True,
    )
    for _ in range(35):
        time.sleep(1)
        m = re.search(
            r"https://[a-z0-9-]+\.trycloudflare\.com",
            log_path.read_text(errors="ignore"),
        )
        if m:
            return m.group(0)
    raise RuntimeError(f"Cloudflare tunnel failed for port {port}. Check {log_path}")


def install_deps() -> None:
    subprocess.run(
        "apt-get update -qq && apt-get install -y -qq ffmpeg espeak fonts-dejavu-core fonts-noto-core",
        shell=True,
        check=True,
    )
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "-q", "-r", "requirements.txt", "edge-tts"],
        check=True,
    )
    # Keep Kaggle's preinstalled CUDA PyTorch intact!
    subprocess.run(
        [
            sys.executable, "-m", "pip", "install", "-q", "--upgrade",
            "diffusers", "transformers", "accelerate", "imageio", "imageio-ffmpeg",
        ],
        check=True,
    )
    if not CF_BIN.exists():
        subprocess.run(
            "curl -fsSL -L https://github.com/cloudflare/cloudflared/releases/latest/download/"
            "cloudflared-linux-amd64 -o /usr/local/bin/cloudflared && chmod +x /usr/local/bin/cloudflared",
            shell=True,
            check=True,
        )


def wait_for_port(port: int, timeout_s: int = 12) -> bool:
    import socket

    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return True
        except OSError:
            time.sleep(0.5)
    return False


def start_studio(studio_url: str, *, live_publish: bool = False) -> None:
    subprocess.run("pkill -f '[g]ateway.py' || true", shell=True)
    time.sleep(1.5)
    env = os.environ.copy()
    env.update({
        "STUDIO_STATE": "/kaggle/working/studio_state" if Path("/kaggle/working").is_dir() else str(SOURCE_ROOT / "state"),
        "PUBLIC_ORIGIN": studio_url,
        "BIND": "127.0.0.1",
        "PORT": "8000",
        "MAIL_MODE": "file",
        "LOCAL_RENDER_WORKERS": "1",
        "STUDIO_TIMEZONE": "Asia/Dhaka",
    })
    if live_publish:
        env["ENABLE_LIVE_PUBLISH"] = "1"
    subprocess.Popen(
        [sys.executable, "gateway.py"],
        env=env,
        cwd=str(SOURCE_ROOT),
        stdin=subprocess.DEVNULL,
        stdout=STUDIO_LOG.open("w"),
        stderr=subprocess.STDOUT,
        start_new_session=True,
        close_fds=True,
    )
    if not wait_for_port(8000, timeout_s=15):
        print("[ERROR] Studio gateway did NOT open port 8000! Last log lines:", flush=True)
        if STUDIO_LOG.exists():
            print("\n".join(STUDIO_LOG.read_text(errors="ignore").splitlines()[-30:]), flush=True)
        raise RuntimeError("Studio gateway failed to start — see /tmp/studio.log above.")


def start_wan(model: str, offload: str) -> None:
    subprocess.run("pkill -f '[w]an_video_server.py' || true", shell=True)
    time.sleep(1)
    clips_dir = "/kaggle/working/scene_clips" if Path("/kaggle/working").is_dir() else str(SOURCE_ROOT / "scene_clips")
    subprocess.Popen(
        [
            sys.executable, "scripts/wan_video_server.py",
            "--model", model,
            "--host", "127.0.0.1",
            "--port", "8090",
            "--offload", offload,
            "--output-dir", clips_dir,
        ],
        cwd=str(SOURCE_ROOT),
        stdin=subprocess.DEVNULL,
        stdout=WAN_LOG.open("w"),
        stderr=subprocess.STDOUT,
        start_new_session=True,
        close_fds=True,
    )


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--restart-studio", action="store_true", help="Pull latest code and restart Studio UI only (keeps Wan 2.2 loaded).")
    parser.add_argument("--skip-install", action="store_true", help="Skip apt/pip setup if already installed.")
    parser.add_argument("--skip-wan", action="store_true", help="Start Studio UI only without loading Wan 2.2.")
    parser.add_argument("--wan-model", default="Wan-AI/Wan2.2-TI2V-5B-Diffusers")
    parser.add_argument("--wan-offload", default="auto", choices=["auto", "balanced", "sequential", "model", "none"])
    parser.add_argument("--live-publish", action="store_true", help="Set ENABLE_LIVE_PUBLISH=1 when YouTube OAuth is configured.")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    os.chdir(SOURCE_ROOT)

    if (SOURCE_ROOT / ".git").is_dir():
        subprocess.run(["git", "pull", "origin", "main"], check=False)

    loaded_secrets = load_kaggle_secrets()
    if not args.restart_studio and not args.skip_install:
        install_deps()

    studio_url = ensure_tunnel(8000, CF_STUDIO_LOG)
    start_studio(studio_url, live_publish=args.live_publish)

    wan_url = ""
    if not args.restart_studio and not args.skip_wan:
        start_wan(args.wan_model, args.wan_offload)
        wan_url = ensure_tunnel(8090, CF_WAN_LOG)
    elif CF_WAN_LOG.exists():
        m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", CF_WAN_LOG.read_text(errors="ignore"))
        wan_url = m.group(0) if m else ""

    time.sleep(2)
    print("=" * 64)
    print("AI REELS STUDIO UI   :", studio_url)
    if wan_url:
        print("WAN 2.2 VIDEO ENGINE :", wan_url)
    print("Loaded Kaggle Secrets:", ", ".join(loaded_secrets) or "none (enter API key in Setup)")
    print("Studio log           : !tail -n 20 /tmp/studio.log")
    print("Wan 2.2 log          : !tail -n 20 /tmp/wan_server.log")
    print("HARD REFRESH BROWSER : Ctrl + Shift + R")
    print("=" * 64)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
