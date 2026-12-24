#!/usr/bin/env python3
"""Single-command Kaggle / Linux video generator & long-form Studio runner.

Supports:
- Short Reels (1-240s) AND Long Videos (multi-chapter 240s+ stitched seamlessly
  with exact SRT timestamp merging).
- AI Model Connections (OpenAI, OpenRouter, Google Gemini OpenAI-compat, Groq,
  Ollama, vLLM, llama.cpp, or any custom OpenAI-compatible endpoint).
- Kling-AI-style external scene clips/images via ``--media-dir`` (e.g. from
  Wan 2.1, CogVideoX, LTX-Video on Kaggle GPU, or Kling/Runway exports),
  composited with Edge neural human voice, background music, SFX, and karaoke
  captions.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import uuid

SOURCE_ROOT = Path(__file__).resolve().parents[1]
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))

LLM_PRESETS: dict[str, dict[str, str]] = {
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "key_env": "OPENAI_API_KEY",
    },
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "key_env": "OPENROUTER_API_KEY",
    },
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "key_env": "GEMINI_API_KEY",
    },
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "key_env": "GROQ_API_KEY",
    },
    "ollama": {
        "base_url": "http://127.0.0.1:11434/v1",
        "key_env": "LOCAL_MODEL_API_KEY",
    },
    "vllm": {
        "base_url": "http://127.0.0.1:8000/v1",
        "key_env": "LOCAL_MODEL_API_KEY",
    },
    "llamacpp": {
        "base_url": "http://127.0.0.1:8080/v1",
        "key_env": "LOCAL_MODEL_API_KEY",
    },
    "custom": {
        "base_url": "",
        "key_env": "OPENAI_API_KEY",
    },
}

_MEDIA_EXT_MAP = {
    ".png": ".png",
    ".jpg": ".jpg",
    ".jpeg": ".jpg",
    ".mp4": ".mp4",
    ".mov": ".mov",
    ".webm": ".webm",
}
_SRT_TIME_RE = re.compile(
    r"(\d{2}):(\d{2}):(\d{2}),(\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2}),(\d{3})"
)


def ensure_tools(*, auto_setup: bool = False) -> dict:
    """Verify FFmpeg, FFprobe, and eSpeak (or flite) are available."""
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    espeak = shutil.which("espeak") or shutil.which("espeak-ng")
    if auto_setup and (not ffmpeg or not ffprobe or not espeak):
        if shutil.which("apt-get"):
            subprocess.run(["apt-get", "update", "-qq"], check=False)
            subprocess.run(
                [
                    "apt-get", "install", "-y", "-qq",
                    "ffmpeg", "espeak", "fonts-dejavu-core", "fonts-noto-core",
                ],
                check=True,
            )
            ffmpeg = shutil.which("ffmpeg")
            ffprobe = shutil.which("ffprobe")
            espeak = shutil.which("espeak") or shutil.which("espeak-ng")
    missing = []
    if not ffmpeg:
        missing.append("ffmpeg")
    if not ffprobe:
        missing.append("ffprobe")
    if not espeak:
        missing.append("espeak")
    if missing:
        raise RuntimeError(
            "Missing required render tools: "
            + ", ".join(missing)
            + ". Run with --auto-setup on Debian/Ubuntu/Kaggle or install ffmpeg & espeak."
        )
    return {"ffmpeg": ffmpeg, "ffprobe": ffprobe, "espeak": espeak}


def _natural_key(path: Path) -> list:
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", path.name)]


def discover_media_files(media_dir: str | Path | None) -> list[Path]:
    """Return supported image/video files sorted in natural scene order.

    If ``media_dir`` is ``"auto"``, checks ``/kaggle/working/scene_clips`` and
    returns any ready clips without failing if the folder is missing or empty
    (hybrid fallback to Studio visuals).
    """
    if not media_dir:
        return []
    if str(media_dir).strip().lower() == "auto":
        default_dir = Path("/kaggle/working/scene_clips")
        if not default_dir.is_dir():
            return []
        folder = default_dir
    else:
        folder = Path(media_dir)
        if not folder.is_dir():
            raise ValueError(f"Media directory does not exist: {folder}")
    files = [
        item for item in folder.iterdir()
        if item.is_file() and item.suffix.lower() in _MEDIA_EXT_MAP
    ]
    return sorted(files, key=_natural_key)


def configure_llm_env(args: argparse.Namespace) -> dict | None:
    """Configure OpenAI-compatible env vars for director.py; return summary or None."""
    provider = getattr(args, "llm_provider", "auto") or "auto"
    base_url = (getattr(args, "llm_base_url", "") or "").strip()
    model = (getattr(args, "llm_model", "") or "").strip()
    api_key = (getattr(args, "llm_api_key", "") or "").strip()

    if provider == "auto":
        if not base_url and not model:
            return None
        preset = LLM_PRESETS["custom"]
    else:
        preset = LLM_PRESETS[provider]
        if not base_url:
            base_url = preset["base_url"]

    if not model:
        return None

    if not api_key:
        api_key = (
            os.getenv(preset["key_env"])
            or os.getenv("OPENAI_API_KEY")
            or os.getenv("LOCAL_MODEL_API_KEY")
            or ""
        )

    if base_url:
        os.environ["OPENAI_BASE_URL"] = base_url.rstrip("/")
    os.environ["OPENAI_MODEL"] = model
    os.environ["AI_MODEL"] = model
    if api_key:
        os.environ["OPENAI_API_KEY"] = api_key
    elif provider in ("ollama", "vllm", "llamacpp") or (
        base_url and "api.openai.com" not in base_url.lower()
    ):
        os.environ.setdefault("OPENAI_API_KEY", "local-kaggle")

    return {
        "provider": provider,
        "base_url": os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"),
        "model": model,
    }


def _parse_script_lines(raw_script: str) -> list[str]:
    return [
        line.strip()
        for line in raw_script.replace("\\n", "\n").splitlines()
        if line.strip()
    ]


def _default_storyboard(lines: list[str]) -> list[dict]:
    visuals = ["orbit", "grid", "pulse"]
    transitions = ["fade", "slide", "zoom"]
    return [
        {
            "narration": text,
            "transition": transitions[idx % len(transitions)],
            "visual": visuals[idx % len(visuals)],
            "visual_kind": "auto",
            "duration": 0,
        }
        for idx, text in enumerate(lines)
    ]


def _build_single_project(
    args: argparse.Namespace,
    *,
    title: str,
    scenes: list[str],
    storyboard: list[dict],
    target_seconds: int,
    plan_meta: dict,
    llm_info: dict | None,
) -> dict:
    project = {
        "title": title,
        "style": args.style,
        "language": args.language,
        "target_seconds": target_seconds,
        "pacing_mode": args.pacing,
        "speed": args.speed,
        "voice": args.voice,
        "voice_provider": args.voice_provider,
        "voice_gender": args.voice_gender,
        "caption_mode": args.captions,
        "music": args.music,
        "sfx": args.sfx,
        "voice_volume": args.voice_volume,
        "music_volume": args.music_volume,
        "scenes": scenes,
        "storyboard": storyboard,
        "_plan_meta": plan_meta,
    }
    if llm_info:
        project["_llm_info"] = llm_info
    return project


def build_project_spec(args: argparse.Namespace) -> dict:
    """Build a single validated AI Reels Studio project spec (up to 240s)."""
    import director
    from duration_policy import validate_scenes, validate_speed, validate_target

    language = args.language
    target_seconds = validate_target(args.duration, allow_auto=False)
    speed = validate_speed(args.speed)
    pacing_mode = args.pacing
    llm_info = configure_llm_env(args)

    if args.script_file:
        raw_script = Path(args.script_file).read_text(encoding="utf-8")
    elif args.script:
        raw_script = args.script
    else:
        raw_script = ""

    if raw_script.strip():
        lines = _parse_script_lines(raw_script)
        scenes = validate_scenes(lines)
        storyboard = _default_storyboard(scenes)
        title = args.title or scenes[0][:60]
        plan_meta = {"source": "script", "warnings": []}
    else:
        topic = (args.topic or "AI Reels Studio Professional Video").strip()
        director_input = {
            "topic": topic,
            "language": language,
            "audience": args.audience,
            "target_seconds": target_seconds,
            "pacing_mode": pacing_mode,
            "speed": speed,
            "provider": "ai" if llm_info else "template",
        }
        plan = director.plan(director_input)
        storyboard = plan["scenes"]
        scenes = [item["narration"] for item in storyboard]
        title = args.title or topic[:60]
        plan_meta = {
            "source": plan["source"],
            "estimated_speech_seconds": plan["estimated_speech_seconds"],
            "warnings": plan["warnings"],
        }

    return _build_single_project(
        args,
        title=title,
        scenes=scenes,
        storyboard=storyboard,
        target_seconds=target_seconds,
        plan_meta=plan_meta,
        llm_info=llm_info,
    )


def build_chapter_specs(args: argparse.Namespace) -> list[dict]:
    """Build 1 or more chapter specs so long videos (240s+) render reliably."""
    import director
    from duration_policy import MAX_SCENES, MAX_VIDEO_SECONDS, validate_speed

    if args.duration < 1:
        raise ValueError("Duration must be at least 1 second")
    validate_speed(args.speed)

    if args.script_file:
        raw_script = Path(args.script_file).read_text(encoding="utf-8")
    elif args.script:
        raw_script = args.script
    else:
        raw_script = ""

    lines = _parse_script_lines(raw_script) if raw_script.strip() else []
    if args.duration <= MAX_VIDEO_SECONDS and len(lines) <= MAX_SCENES:
        return [build_project_spec(args)]

    llm_info = configure_llm_env(args)
    chapters: list[dict] = []
    if lines:
        from duration_policy import MAX_SCENE_CHARS, validate_scenes

        bounded_lines: list[str] = []
        for line in lines:
            if len(line) <= MAX_SCENE_CHARS:
                bounded_lines.append(line)
            else:
                from duration_policy import split_script
                bounded_lines.extend(split_script(line))
        chunks = [
            bounded_lines[i:i + MAX_SCENES]
            for i in range(0, len(bounded_lines), MAX_SCENES)
        ]
        total_lines = len(bounded_lines)
        remaining_seconds = args.duration
        for idx, chunk in enumerate(chunks):
            if idx == len(chunks) - 1:
                chap_seconds = max(1, min(MAX_VIDEO_SECONDS, remaining_seconds))
            else:
                share = round(args.duration * (len(chunk) / total_lines))
                chap_seconds = max(1, min(MAX_VIDEO_SECONDS, share))
                remaining_seconds = max(1, remaining_seconds - chap_seconds)
            scenes = validate_scenes(chunk)
            storyboard = _default_storyboard(scenes)
            title = f"{args.title or scenes[0][:48]} (Part {idx + 1})"
            chapters.append(
                _build_single_project(
                    args,
                    title=title,
                    scenes=scenes,
                    storyboard=storyboard,
                    target_seconds=chap_seconds,
                    plan_meta={"source": "script", "chapter": idx + 1, "warnings": []},
                    llm_info=llm_info,
                )
            )
        return chapters

    # Topic-based long video: plan sequential chapters within MAX_VIDEO_SECONDS.
    base_topic = (args.topic or "AI Reels Studio Professional Video").strip()
    chapter_count = math.ceil(args.duration / MAX_VIDEO_SECONDS)
    remaining = args.duration
    for idx in range(chapter_count):
        chap_seconds = min(MAX_VIDEO_SECONDS, remaining)
        remaining -= chap_seconds
        chap_topic = f"{base_topic} — Part {idx + 1} of {chapter_count}"[:150]
        plan = director.plan({
            "topic": chap_topic,
            "language": args.language,
            "audience": args.audience,
            "target_seconds": chap_seconds,
            "pacing_mode": args.pacing,
            "speed": args.speed,
            "provider": "ai" if llm_info else "template",
        })
        storyboard = plan["scenes"]
        scenes = [item["narration"] for item in storyboard]
        chapters.append(
            _build_single_project(
                args,
                title=f"{args.title or base_topic[:48]} (Part {idx + 1})",
                scenes=scenes,
                storyboard=storyboard,
                target_seconds=chap_seconds,
                plan_meta={
                    "source": plan["source"],
                    "chapter": idx + 1,
                    "estimated_speech_seconds": plan["estimated_speech_seconds"],
                    "warnings": plan["warnings"],
                },
                llm_info=llm_info,
            )
        )
    return chapters


def stage_scene_media(
    project: dict,
    media_files: list[Path],
    work_dir: Path,
    *,
    media_fit: str = "cover",
    start_index: int = 0,
) -> int:
    """Attach external AI-generated video/image clips to scenes in ``work_dir``."""
    import studio_media

    if not media_files:
        return 0
    if media_fit not in ("cover", "contain"):
        raise ValueError("media_fit must be 'cover' or 'contain'")

    media_assets = dict(project.get("media_assets") or {})
    attached = 0
    for offset, scene in enumerate(project.get("storyboard", [])):
        media_idx = start_index + offset
        if media_idx >= len(media_files):
            break
        src = media_files[media_idx]
        ext = _MEDIA_EXT_MAP[src.suffix.lower()]
        raw_size = src.stat().st_size
        if raw_size <= 0 or raw_size > studio_media.MAX_BYTES:
            raise ValueError(f"Unsupported media file size for {src.name}")

        digest = hashlib.sha256()
        with src.open("rb") as fh:
            for block in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(block)
        sha256 = digest.hexdigest()

        asset_id = uuid.uuid4().hex
        staged_file = work_dir / f"media-{asset_id}{ext}"
        shutil.copyfile(src, staged_file)
        os.chmod(staged_file, 0o600)

        width, height, duration, has_audio, codec = studio_media._probe(staged_file, ext)
        kind, mime, _, _ = studio_media.FORMATS[ext]
        media_assets[asset_id] = {
            "id": asset_id,
            "kind": kind,
            "extension": ext,
            "mime_type": mime,
            "bytes": raw_size,
            "sha256": sha256,
            "width": width,
            "height": height,
            "duration": float(duration),
            "has_audio": bool(has_audio),
            "codec": codec,
        }
        scene["media_asset_id"] = asset_id
        scene["media_fit"] = media_fit
        scene["media_start"] = 0.0
        attached += 1

    if media_assets:
        project["media_assets"] = media_assets
    return attached


def _format_srt_timestamp(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(ms_total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def _time_to_seconds(h: str, m: str, s: str, ms: str) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


def merge_srt_files(srt_paths: list[Path], durations: list[float], output_path: Path) -> None:
    """Merge per-chapter SRT files with cumulative timestamp offsets."""
    offset = 0.0
    counter = 1
    blocks: list[str] = []
    for path, duration in zip(srt_paths, durations):
        text = path.read_text(encoding="utf-8").strip() if path.is_file() else ""
        if text:
            for raw_block in re.split(r"\n\s*\n", text):
                lines = raw_block.strip().splitlines()
                if len(lines) < 2:
                    continue
                match = _SRT_TIME_RE.search(lines[1] if _SRT_TIME_RE.search(lines[1]) else lines[0])
                if not match:
                    continue
                start = _time_to_seconds(*match.groups()[:4]) + offset
                end = _time_to_seconds(*match.groups()[4:]) + offset
                caption_lines = lines[2:] if _SRT_TIME_RE.search(lines[1]) else lines[1:]
                blocks.append(
                    f"{counter}\n"
                    f"{_format_srt_timestamp(start)} --> {_format_srt_timestamp(end)}\n"
                    + "\n".join(caption_lines)
                )
                counter += 1
        offset += max(0.0, float(duration))
    output_path.write_text(("\n\n".join(blocks) + "\n") if blocks else "", encoding="utf-8")


def _probe_duration(mp4_path: Path) -> float:
    proc = subprocess.run(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(mp4_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return float(proc.stdout.strip())


def concat_mp4_files(mp4_paths: list[Path], output_path: Path) -> None:
    """Concatenate chapter MP4 files seamlessly using FFmpeg concat demuxer."""
    if len(mp4_paths) == 1:
        shutil.copyfile(mp4_paths[0], output_path)
        return
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as fh:
        list_path = Path(fh.name)
        for path in mp4_paths:
            escaped = str(path.resolve()).replace("'", "'\\''")
            fh.write(f"file '{escaped}'\n")
    try:
        subprocess.run(
            [
                "ffmpeg", "-y", "-f", "concat", "-safe", "0",
                "-i", str(list_path), "-c", "copy", "-movflags", "+faststart",
                str(output_path),
            ],
            check=True,
            capture_output=True,
        )
    finally:
        list_path.unlink(missing_ok=True)


def render_to_output(
    project: dict,
    output_dir: Path,
    *,
    quiet: bool = False,
    media_files: list[Path] | None = None,
    media_fit: str = "cover",
    media_start_index: int = 0,
) -> dict:
    """Render one project using AI Reels Studio engine and save artifacts."""
    import engine
    import projects

    output_dir.mkdir(parents=True, exist_ok=True)
    plan_meta = project.pop("_plan_meta", {})
    llm_info = project.pop("_llm_info", None)

    def progress(done: int, total: int) -> None:
        if not quiet:
            print(f"[render] step {done}/{total}", flush=True)

    with tempfile.TemporaryDirectory(prefix="kaggle-reels-") as tmp:
        work = Path(tmp)
        attached = 0
        if media_files:
            attached = stage_scene_media(
                project, media_files, work,
                media_fit=media_fit, start_index=media_start_index,
            )
        engine.render_video(project, work, projects.STYLES, progress)
        mp4_dst = output_dir / "video.mp4"
        srt_dst = output_dir / "captions.srt"
        report_dst = output_dir / "render_report.json"
        shutil.copyfile(work / "video.mp4", mp4_dst)
        shutil.copyfile(work / "captions.srt", srt_dst)
        report = {
            "title": project["title"],
            "style": project["style"],
            "language": project["language"],
            "pacing_mode": project["pacing_mode"],
            "target_seconds": project["target_seconds"],
            "attached_media_scenes": attached,
            "llm": llm_info,
            "plan": plan_meta,
            "visual_sync": project.get("visual_sync"),
            "outputs": {
                "video_mp4": str(mp4_dst),
                "captions_srt": str(srt_dst),
                "report_json": str(report_dst),
            },
        }
        report_dst.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        return report


def render_chapters_to_output(
    chapters: list[dict],
    output_dir: Path,
    *,
    quiet: bool = False,
    media_files: list[Path] | None = None,
    media_fit: str = "cover",
) -> dict:
    """Render 1+ chapters and stitch into a single long-form MP4 + SRT."""
    if len(chapters) == 1:
        return render_to_output(
            chapters[0], output_dir, quiet=quiet,
            media_files=media_files, media_fit=media_fit, media_start_index=0,
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    chapter_mp4s: list[Path] = []
    chapter_srts: list[Path] = []
    chapter_durations: list[float] = []
    chapter_reports: list[dict] = []
    media_cursor = 0

    with tempfile.TemporaryDirectory(prefix="kaggle-long-") as tmp:
        tmp_root = Path(tmp)
        for idx, chapter in enumerate(chapters, start=1):
            if not quiet:
                print(f"[chapter] rendering {idx}/{len(chapters)}: {chapter['title']}", flush=True)
            chap_dir = tmp_root / f"chapter-{idx:02d}"
            rep = render_to_output(
                chapter, chap_dir, quiet=quiet,
                media_files=media_files, media_fit=media_fit,
                media_start_index=media_cursor,
            )
            media_cursor += len(chapter.get("scenes", []))
            mp4 = chap_dir / "video.mp4"
            srt = chap_dir / "captions.srt"
            chapter_mp4s.append(mp4)
            chapter_srts.append(srt)
            chapter_durations.append(_probe_duration(mp4))
            chapter_reports.append(rep)

        mp4_dst = output_dir / "video.mp4"
        srt_dst = output_dir / "captions.srt"
        report_dst = output_dir / "render_report.json"
        concat_mp4_files(chapter_mp4s, mp4_dst)
        merge_srt_files(chapter_srts, chapter_durations, srt_dst)

        report = {
            "title": chapters[0]["title"].replace(" (Part 1)", ""),
            "mode": "long_form_chapters",
            "chapter_count": len(chapters),
            "total_duration_seconds": round(sum(chapter_durations), 3),
            "style": chapters[0]["style"],
            "language": chapters[0]["language"],
            "chapters": chapter_reports,
            "outputs": {
                "video_mp4": str(mp4_dst),
                "captions_srt": str(srt_dst),
                "report_json": str(report_dst),
            },
        }
        report_dst.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        return report


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--topic", default="", help="Topic/prompt for AI Director script generation.")
    parser.add_argument("--script", default="", help="Full narration script (newline-separated scenes).")
    parser.add_argument("--script-file", default="", help="Path to a text file containing the script.")
    parser.add_argument("--title", default="", help="Video title.")
    parser.add_argument("--audience", default="general", help="Target audience for AI Director.")
    parser.add_argument("--style", default="cinematic", choices=["cinematic", "minimal", "neon", "bold"])
    parser.add_argument("--language", default="en", choices=["en", "bn"])
    parser.add_argument("--duration", type=int, default=20, help="Target duration in seconds. >240s uses multi-chapter long-video mode.")
    parser.add_argument("--pacing", default="natural", choices=["natural", "exact"])
    parser.add_argument("--speed", type=int, default=0, help="Speech speed adjustment (-30 to 30).")
    parser.add_argument("--voice", default="default", help="Voice profile name.")
    parser.add_argument("--voice-provider", default="edge", choices=["edge", "offline"], help="Voice engine (edge=neural human voice, offline=espeak).")
    parser.add_argument("--voice-gender", default="female", choices=["female", "male"], help="Voice gender.")
    parser.add_argument("--captions", default="karaoke", choices=["karaoke", "phrase", "off"])
    parser.add_argument("--music", dest="music", action="store_true", default=True)
    parser.add_argument("--no-music", dest="music", action="store_false")
    parser.add_argument("--sfx", dest="sfx", action="store_true", default=True)
    parser.add_argument("--no-sfx", dest="sfx", action="store_false")
    parser.add_argument("--voice-volume", type=float, default=1.0)
    parser.add_argument("--music-volume", type=float, default=1.0)
    parser.add_argument(
        "--llm-provider",
        default="auto",
        choices=["auto", *LLM_PRESETS.keys()],
        help="AI model provider preset for script generation.",
    )
    parser.add_argument("--llm-base-url", default="", help="Optional OpenAI-compatible LLM URL (e.g. http://127.0.0.1:11434/v1).")
    parser.add_argument("--llm-model", default="", help="Optional LLM model ID served by --llm-provider / --llm-base-url.")
    parser.add_argument("--llm-api-key", default="", help="Optional API key (defaults to env vars / Kaggle Secrets).")
    parser.add_argument(
        "--media-dir",
        default="auto",
        help="Folder of AI-generated scene clips/images (default 'auto' uses /kaggle/working/scene_clips if present, else Studio visuals).",
    )
    parser.add_argument("--media-fit", default="cover", choices=["cover", "contain"])
    parser.add_argument("--output", type=Path, default=Path("/kaggle/working/output") if Path("/kaggle/working").is_dir() else Path("./kaggle_output"))
    parser.add_argument("--auto-setup", action="store_true", help="Install ffmpeg, espeak, and fonts via apt-get if missing.")
    parser.add_argument("--quiet", action="store_true")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    ensure_tools(auto_setup=args.auto_setup)
    media_files = discover_media_files(args.media_dir)
    chapters = build_chapter_specs(args)
    report = render_chapters_to_output(
        chapters,
        args.output.resolve(),
        quiet=args.quiet,
        media_files=media_files,
        media_fit=args.media_fit,
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
