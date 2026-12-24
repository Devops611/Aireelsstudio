#!/usr/bin/env python3
"""All-in-one Kaggle launcher for Wan 2.2 T2V-A14B GGUF (ComfyUI + Cloudflare Tunnel).

Steps performed in order:
1. Check disk space and install ComfyUI, ComfyUI-GGUF, ComfyUI-VideoHelperSuite, and cloudflared.
2. Download exact Wan 2.2 T2V-A14B GGUF weights (HighNoise + LowNoise), UMT5-XXL FP8 encoder, and Wan VAE.
3. Launch ComfyUI detached on 127.0.0.1:8188 (--lowvram) and verify port readiness.
4. Launch Cloudflare Quick Tunnel and print the public https://*.trycloudflare.com URL.
"""
from __future__ import annotations

import argparse
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import time


COMFY_DIR = pathlib.Path("/tmp/ComfyUI")
OUT_DIR = pathlib.Path("/kaggle/working/scene_clips") if pathlib.Path("/kaggle/working").is_dir() else pathlib.Path("./scene_clips")
COMFY_LOG = pathlib.Path("/tmp/comfyui.log")
TUNNEL_LOG = pathlib.Path("/tmp/comfy_tunnel.log")
CLOUDFLARED_BIN = pathlib.Path("/usr/local/bin/cloudflared")
CLOUDFLARED_URL = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64"


def run(cmd: list[str], cwd: pathlib.Path | None = None) -> None:
    print(f"$ {' '.join(cmd)}", flush=True)
    subprocess.run(cmd, cwd=str(cwd) if cwd else None, check=True)


def wait_for_port(host: str, port: int, timeout: int = 90) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=1.5):
                return True
        except OSError:
            time.sleep(1.5)
    return False


def print_disk_space() -> None:
    for path in ("/tmp", "/kaggle/working"):
        p = pathlib.Path(path)
        if p.exists():
            usage = shutil.disk_usage(p)
            free_gb = usage.free / (1024 ** 3)
            print(f"[disk] {path}: {free_gb:.1f} GB free", flush=True)


def install_comfy_and_deps(comfy_dir: pathlib.Path) -> None:
    print("\n=== Step 1/4: Installing ComfyUI, custom nodes & packages ===", flush=True)
    if not comfy_dir.exists():
        run(["git", "clone", "--depth", "1", "https://github.com/comfyanonymous/ComfyUI.git", str(comfy_dir)])
    run([sys.executable, "-m", "pip", "install", "-q", "-r", str(comfy_dir / "requirements.txt"), "huggingface_hub", "gguf"])

    nodes_dir = comfy_dir / "custom_nodes"
    nodes_dir.mkdir(parents=True, exist_ok=True)
    repos = [
        ("ComfyUI-GGUF", "https://github.com/city96/ComfyUI-GGUF.git"),
        ("ComfyUI-VideoHelperSuite", "https://github.com/Kosinkadink/ComfyUI-VideoHelperSuite.git"),
    ]
    for name, repo_url in repos:
        target = nodes_dir / name
        if not target.exists():
            run(["git", "clone", "--depth", "1", repo_url, str(target)])
        req = target / "requirements.txt"
        if req.exists():
            run([sys.executable, "-m", "pip", "install", "-q", "-r", str(req)])

    if not CLOUDFLARED_BIN.exists():
        run(["curl", "-fsSL", "-L", CLOUDFLARED_URL, "-o", str(CLOUDFLARED_BIN)])
        CLOUDFLARED_BIN.chmod(0o755)


def model_manifest(quant: str) -> list[tuple[str, str, str]]:
    return [
        ("QuantStack/Wan2.2-T2V-A14B-GGUF", f"HighNoise/Wan2.2-T2V-A14B-HighNoise-{quant}.gguf", "models/unet"),
        ("QuantStack/Wan2.2-T2V-A14B-GGUF", f"LowNoise/Wan2.2-T2V-A14B-LowNoise-{quant}.gguf", "models/unet"),
        ("Comfy-Org/Wan_2.1_ComfyUI_repackaged", "split_files/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors", "models/text_encoders"),
        ("Comfy-Org/Wan_2.1_ComfyUI_repackaged", "split_files/vae/wan_2.1_vae.safetensors", "models/vae"),
    ]


def download_models(comfy_dir: pathlib.Path, quant: str) -> None:
    print(f"\n=== Step 2/4: Downloading Wan 2.2 T2V-A14B ({quant}) + Encoder + VAE ===", flush=True)
    from huggingface_hub import hf_hub_download

    for repo_id, filename, subdir in model_manifest(quant):
        dest_dir = comfy_dir / subdir
        dest_dir.mkdir(parents=True, exist_ok=True)
        final_path = dest_dir / pathlib.Path(filename).name
        if final_path.exists() and final_path.stat().st_size > 1_000_000:
            size_gb = final_path.stat().st_size / (1024 ** 3)
            print(f"[skip] Already exists: {final_path.name} ({size_gb:.2f} GB)", flush=True)
            continue

        print(f"[download] {repo_id} -> {filename}", flush=True)
        downloaded = pathlib.Path(
            hf_hub_download(repo_id=repo_id, filename=filename, local_dir=str(dest_dir))
        )
        if downloaded.resolve() != final_path.resolve() and not final_path.exists():
            downloaded.rename(final_path)
        size_gb = final_path.stat().st_size / (1024 ** 3)
        print(f"[ok] Saved {final_path} ({size_gb:.2f} GB)", flush=True)


def stop_existing() -> None:
    subprocess.run(["pkill", "-f", "[C]omfyUI/main.py"], check=False)
    subprocess.run(["pkill", "-f", "[c]loudflared tunnel --url http://127.0.0.1:8188"], check=False)
    time.sleep(1)


def start_comfy(comfy_dir: pathlib.Path, out_dir: pathlib.Path, port: int, vram_flag: str) -> None:
    print(f"\n=== Step 3/4: Starting ComfyUI on 127.0.0.1:{port} ({vram_flag}) ===", flush=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    log_fh = open(COMFY_LOG, "w")
    subprocess.Popen(
        [
            sys.executable,
            str(comfy_dir / "main.py"),
            "--listen",
            "127.0.0.1",
            "--port",
            str(port),
            vram_flag,
            "--output-directory",
            str(out_dir),
        ],
        cwd=str(comfy_dir),
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
    )
    if wait_for_port("127.0.0.1", port, timeout=120):
        print(f"[ok] ComfyUI is listening on http://127.0.0.1:{port}", flush=True)
    else:
        print(f"[warn] ComfyUI did not open port {port} yet. Check: tail -n 40 {COMFY_LOG}", flush=True)


def start_tunnel(port: int) -> str | None:
    print(f"\n=== Step 4/4: Starting Cloudflare Quick Tunnel for port {port} ===", flush=True)
    TUNNEL_LOG.write_text("", encoding="utf-8")
    log_fh = open(TUNNEL_LOG, "w")
    subprocess.Popen(
        [str(CLOUDFLARED_BIN), "tunnel", "--url", f"http://127.0.0.1:{port}"],
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
    )
    for _ in range(45):
        time.sleep(1)
        text = TUNNEL_LOG.read_text(encoding="utf-8", errors="ignore")
        match = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", text)
        if match:
            return match.group(0)
    return None


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quant", default="Q4_K_M", choices=["Q3_K_M", "Q4_K_M", "Q5_K_M", "Q6_K", "Q8_0"])
    parser.add_argument("--port", type=int, default=8188)
    parser.add_argument("--comfy-dir", type=pathlib.Path, default=COMFY_DIR)
    parser.add_argument("--output-dir", type=pathlib.Path, default=OUT_DIR)
    parser.add_argument("--vram-mode", default="--lowvram", choices=["--lowvram", "--normalvram", "--highvram", "--cpu"])
    parser.add_argument("--skip-download", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    print_disk_space()
    install_comfy_and_deps(args.comfy_dir)
    if not args.skip_download:
        download_models(args.comfy_dir, args.quant)
    stop_existing()
    start_comfy(args.comfy_dir, args.output_dir, args.port, args.vram_mode)
    url = start_tunnel(args.port)

    print("\n============================================================")
    print("COMFYUI (Wan 2.2 T2V-A14B GGUF) URL:", url or f"Not ready — check {TUNNEL_LOG}")
    print(f"HighNoise UNet : Wan2.2-T2V-A14B-HighNoise-{args.quant}.gguf")
    print(f"LowNoise  UNet : Wan2.2-T2V-A14B-LowNoise-{args.quant}.gguf")
    print("Text Encoder   : umt5_xxl_fp8_e4m3fn_scaled.safetensors")
    print("VAE            : wan_2.1_vae.safetensors")
    print(f"Output Dir     : {args.output_dir}")
    print(f"Logs           : tail -n 40 {COMFY_LOG}")
    print("============================================================", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
