#!/usr/bin/env python3
"""Generate per-scene cinematic video clips using Wan 2.2 (Diffusers).

Produces naturally sorted clips (``scene_001.mp4``, ``scene_002.mp4``, ...)
ready to pass straight into::

    python3 scripts/kaggle_render.py --media-dir /kaggle/working/scene_clips ...

Recommended model for single-GPU / Kaggle workflows:
- ``Wan-AI/Wan2.2-TI2V-5B-Diffusers`` (5B hybrid Text/Image-to-Video).

NOTE: On Kaggle T4 (16GB VRAM), keep ``--offload sequential``,
``--height 832 --width 480`` (or ``480x832``), and ``--num-frames 49`` to avoid
out-of-memory errors.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--model",
        default="Wan-AI/Wan2.2-TI2V-5B-Diffusers",
        help="Hugging Face Diffusers model ID.",
    )
    parser.add_argument(
        "--prompts-file",
        default="",
        help="Text file with one visual prompt per line.",
    )
    parser.add_argument(
        "--prompt",
        action="append",
        default=[],
        help="Single visual prompt (can be passed multiple times).",
    )
    parser.add_argument(
        "--style-suffix",
        default=", cinematic lighting, photorealistic, smooth camera motion, high detail, 4k",
        help="Appended to every scene prompt for consistent visual quality.",
    )
    parser.add_argument(
        "--negative-prompt",
        default="low quality, blurry, watermark, text, distorted, flickering, static frame",
    )
    parser.add_argument("--height", type=int, default=832, help="Portrait default: 832 (or 704/480).")
    parser.add_argument("--width", type=int, default=480, help="Portrait default: 480 (or 1280/832).")
    parser.add_argument("--num-frames", type=int, default=49, help="Frame count per clip (e.g. 49 or 81).")
    parser.add_argument("--fps", type=int, default=16, help="Export FPS for Wan clips.")
    parser.add_argument("--steps", type=int, default=30, help="Diffusion inference steps.")
    parser.add_argument("--guidance-scale", type=float, default=5.0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--dtype",
        default="auto",
        choices=["auto", "fp16", "bf16"],
        help="auto picks bf16 on Ampere+ (cc>=8) and fp16 on T4/P100.",
    )
    parser.add_argument(
        "--offload",
        default="auto",
        choices=["auto", "balanced", "sequential", "model", "none"],
        help=(
            "VRAM strategy: auto uses 'balanced' across 2+ GPUs (e.g. Kaggle T4 x2 ~30GB), "
            "otherwise 'sequential' CPU offload for a single 16GB GPU."
        ),
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("/kaggle/working/scene_clips")
        if Path("/kaggle/working").is_dir()
        else Path("./scene_clips"),
    )
    parser.add_argument(
        "--skip-existing",
        action="store_true",
        default=True,
        help="Resume safely by skipping clips that already exist.",
    )
    parser.add_argument("--no-skip-existing", dest="skip_existing", action="store_false")
    return parser.parse_args(argv)


def load_prompts(args: argparse.Namespace) -> list[str]:
    prompts: list[str] = [p.strip() for p in args.prompt if p.strip()]
    if args.prompts_file:
        text = Path(args.prompts_file).read_text(encoding="utf-8")
        prompts.extend(line.strip() for line in text.splitlines() if line.strip())
    if not prompts:
        raise ValueError("Provide at least one prompt via --prompt or --prompts-file")
    return prompts


def main(argv=None) -> int:
    args = parse_args(argv)
    prompts = load_prompts(args)

    try:
        import torch
        from diffusers import WanPipeline
        from diffusers.utils import export_to_video
    except ImportError as exc:
        raise SystemExit(
            "Missing Wan 2.2 dependencies. Run:\n"
            "  pip install --upgrade torch diffusers transformers accelerate imageio imageio-ffmpeg"
        ) from exc

    if args.dtype == "auto":
        use_bf16 = torch.cuda.is_available() and torch.cuda.get_device_capability(0)[0] >= 8
        torch_dtype = torch.bfloat16 if use_bf16 else torch.float16
    else:
        torch_dtype = torch.bfloat16 if args.dtype == "bf16" else torch.float16

    gpu_count = torch.cuda.device_count() if torch.cuda.is_available() else 0
    offload = args.offload
    if offload == "auto":
        offload = "balanced" if gpu_count >= 2 else "sequential"

    print(
        f"[wan2.2] Loading {args.model} "
        f"(gpus={gpu_count}, dtype={torch_dtype}, strategy={offload})",
        flush=True,
    )
    if offload == "balanced" and gpu_count >= 2:
        try:
            pipe = WanPipeline.from_pretrained(
                args.model,
                torch_dtype=torch_dtype,
                device_map="balanced",
            )
            if hasattr(pipe, "vae") and hasattr(pipe.vae, "enable_tiling"):
                pipe.vae.enable_tiling()
        except Exception as exc:
            print(
                f"[wan2.2] device_map='balanced' unavailable ({exc}); "
                "falling back to sequential CPU offload.",
                flush=True,
            )
            pipe = WanPipeline.from_pretrained(args.model, torch_dtype=torch_dtype)
            if hasattr(pipe, "vae") and hasattr(pipe.vae, "enable_tiling"):
                pipe.vae.enable_tiling()
            pipe.enable_sequential_cpu_offload()
    else:
        pipe = WanPipeline.from_pretrained(args.model, torch_dtype=torch_dtype)
        if hasattr(pipe, "vae") and hasattr(pipe.vae, "enable_tiling"):
            pipe.vae.enable_tiling()
        if offload == "sequential":
            pipe.enable_sequential_cpu_offload()
        elif offload == "model":
            pipe.enable_model_cpu_offload()
        elif offload == "balanced":
            print(
                "[wan2.2] Less than 2 GPUs detected; using sequential CPU offload.",
                flush=True,
            )
            pipe.enable_sequential_cpu_offload()
        elif gpu_count >= 1:
            pipe.to("cuda")

    args.output_dir.mkdir(parents=True, exist_ok=True)
    for idx, raw_prompt in enumerate(prompts, start=1):
        out_path = args.output_dir / f"scene_{idx:03d}.mp4"
        if args.skip_existing and out_path.is_file() and out_path.stat().st_size > 0:
            print(f"[wan2.2] [{idx}/{len(prompts)}] Skipping existing {out_path.name}", flush=True)
            continue

        full_prompt = f"{raw_prompt}{args.style_suffix}" if args.style_suffix else raw_prompt
        print(f"[wan2.2] [{idx}/{len(prompts)}] Generating {out_path.name}...", flush=True)
        generator = torch.Generator(device="cpu").manual_seed(args.seed + idx)
        output = pipe(
            prompt=full_prompt,
            negative_prompt=args.negative_prompt,
            height=args.height,
            width=args.width,
            num_frames=args.num_frames,
            num_inference_steps=args.steps,
            guidance_scale=args.guidance_scale,
            generator=generator,
        )
        frames = output.frames[0]
        export_to_video(frames, str(out_path), fps=args.fps)
        print(f"[wan2.2] Saved {out_path}", flush=True)

    print(f"[wan2.2] Done! Clips ready in {args.output_dir}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
