#!/usr/bin/env python3
"""Read-only local-model diagnostics. No installation, download, or generation."""
from __future__ import annotations

import argparse
import csv
import importlib.metadata
import io
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys

SOURCE_ROOT = Path(__file__).resolve().parents[1]
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))
from scripts.gpu_bridge import BridgeError, endpoint


def gpu_observations():
    """Ask only the installed NVIDIA utility; no CUDA/PyTorch installation."""
    binary = shutil.which("nvidia-smi")
    if not binary:
        return {"status": "not_detected", "devices": [],
                "detail": "nvidia-smi was not found; this does not rule out a different GPU backend."}
    try:
        result = subprocess.run([binary,
            "--query-gpu=name,memory.total,driver_version,compute_cap",
            "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=8, check=False)
        has_compute = result.returncode == 0
        if not has_compute:
            result = subprocess.run([binary,
                "--query-gpu=name,memory.total,driver_version",
                "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=8, check=False)
        if result.returncode or len(result.stdout) > 32768:
            return {"status": "unavailable", "devices": [], "detail": "The installed NVIDIA query did not succeed."}
        devices = []
        for row in csv.reader(io.StringIO(result.stdout)):
            if len(row) != (4 if has_compute else 3) or len(devices) >= 32:
                continue
            name, memory, driver = [item.strip() for item in row[:3]]
            if (not name or len(name) > 120 or any(ord(c) < 32 or ord(c) == 127 for c in name)
                    or not re.fullmatch(r"[0-9.]+", driver)):
                continue
            try:
                memory_mib = int(float(memory))
            except (ValueError, OverflowError):
                memory_mib = None
            compute = row[3].strip() if has_compute else None
            if compute and not re.fullmatch(r"\d+\.\d+", compute):
                compute = None
            device = {"name": name, "memory_mib": memory_mib,
                      "driver_version": driver, "compute_capability": compute}
            if compute:
                pair = tuple(int(part) for part in compute.split("."))
                device["vllm_current_nvidia_architecture_floor"] = pair >= (7, 5)
            devices.append(device)
        return {"status": "observed" if devices else "unavailable", "devices": devices,
                "detail": "Observed hardware only; driver/build, model memory, context, and runtime support still require checking."}
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        return {"status": "unavailable", "devices": [], "detail": "The NVIDIA query timed out or was unavailable."}


def report(*, adapter="openai", base_url=None, local_api_key_env="LOCAL_MODEL_API_KEY", network=False):
    version = None
    try:
        version = importlib.metadata.version("vllm")
    except importlib.metadata.PackageNotFoundError:
        pass
    if version is not None and not re.fullmatch(r"[A-Za-z0-9.+_-]{1,80}", version):
        version = "installed"
    result = {
        "tool": "AI Reels Studio model doctor", "version": "2.4",
        "scope": "Read-only diagnostics. No model downloads, installs, inference, or GPU performance guarantee.",
        "python": platform.python_version(), "system": platform.system(),
        "runtimes": {"vllm": {"executable_found": bool(shutil.which("vllm")), "package_version": version},
                     "ollama": {"executable_found": bool(shutil.which("ollama"))},
                     "llama_cpp": {"executable_found": bool(shutil.which("llama-server"))}},
        "nvidia": gpu_observations(),
        "network": {"enabled": bool(network), "status": "not_requested", "models": []},
        "notes": ["GPU visibility does not prove that a model fits or that inference is accelerated.",
                  "A model list proves only discovery. Use Studio's explicit connection test for actual text generation.",
                  "Kaggle/session capacity and limits must be read in the current account UI."],
    }
    if network:
        if adapter not in {"openai", "ollama"} or not base_url:
            raise BridgeError("configuration")
        fixed, origin = endpoint(base_url, local_only=True)
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,79}", local_api_key_env):
            raise BridgeError("configuration")
        try:
            os.environ["MODEL_ALLOWED_ORIGINS"] = origin
            from model_providers import discover, validate_config
            config = validate_config({"adapter": adapter, "base_url": fixed,
                "model": "discovery-only", "max_output_tokens": 128, "timeout_seconds": 10,
                "json_mode": False, "token_parameter": "max_tokens"})
            rows = discover(config, os.environ.get(local_api_key_env, ""))
            result["network"] = {"enabled": True, "status": "discovery_succeeded",
                                 "models": rows, "actual_chat_tested": False}
        except Exception:
            result["network"] = {"enabled": True, "status": "discovery_failed", "models": [],
                                 "actual_chat_tested": False,
                                 "detail": "Model discovery failed. Check the local service and authentication; no inference was attempted."}
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--network", action="store_true", help="Explicitly GET the configured local runtime's model list; no chat generation.")
    parser.add_argument("--adapter", choices=("openai", "ollama"), default="openai")
    parser.add_argument("--base-url", help="Loopback runtime URL; OpenAI ends /v1, native Ollama uses root.")
    parser.add_argument("--local-api-key-env", default="LOCAL_MODEL_API_KEY")
    args = parser.parse_args(argv)
    try:
        result = report(adapter=args.adapter, base_url=args.base_url,
                        local_api_key_env=args.local_api_key_env, network=args.network)
    except BridgeError as error:
        print(json.dumps({"error": str(error), "code": error.code}), flush=True)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False), flush=True)
    return 1 if result["network"]["status"] == "discovery_failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
