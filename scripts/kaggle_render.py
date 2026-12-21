#!/usr/bin/env python3
"""Single-command Kaggle / Linux video generator & Studio runner.

Generates a complete 1080x1920 30fps MP4 with voice narration, background
music, cut sound effects, procedural/3D visuals, headlines, karaoke/phrase
captions, SRT subtitles, and a visual_sync JSON receipt.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

SOURCE_ROOT = Path(__file__).resolve().parents[1]
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))


def ensure_tools(*, auto_setup: bool = False) -> dict:
    """Verify FFmpeg, FFprobe, and eSpeak (or flite) are available."""
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    espeak = shutil.which("espeak") or shutil.which("espeak-ng")
    if auto_setup and (not ffmpeg or not ffprobe or not espeak):
        if shutil.which("apt-get"):
            subprocess.run(
                ["apt-get", "update", "-qq"],
                check=False,
            )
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


def build_project_spec(args: argparse.Namespace) -> dict:
    """Build a validated AI Reels Studio project dictionary from CLI args."""
    import director
    from duration_policy import validate_scenes, validate_speed, validate_target

    language = args.language
    target_seconds = validate_target(args.duration, allow_auto=False)
    speed = validate_speed(args.speed)
    pacing_mode = args.pacing

    if args.script_file:
        raw_script = Path(args.script_file).read_text(encoding="utf-8")
    elif args.script:
        raw_script = args.script
    else:
        raw_script = ""

    if raw_script.strip():
        lines = [line.strip() for line in raw_script.replace("\\n", "\n").splitlines() if line.strip()]
        scenes = validate_scenes(lines)
        storyboard = [
            {
                "narration": text,
                "transition": "fade",
                "visual": "orbit",
                "visual_kind": "auto",
                "duration": 0,
            }
            for text in scenes
        ]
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
            "provider": "ai" if args.llm_base_url and args.llm_model else "template",
        }
        if args.llm_base_url and args.llm_model:
            os.environ["OPENAI_BASE_URL"] = args.llm_base_url.rstrip("/")
            os.environ["AI_MODEL"] = args.llm_model
            os.environ.setdefault("OPENAI_API_KEY", os.getenv("LOCAL_MODEL_API_KEY", "local-kaggle"))
        plan = director.plan(director_input)
        storyboard = plan["scenes"]
        scenes = [item["narration"] for item in storyboard]
        title = args.title or topic[:60]
        plan_meta = {
            "source": plan["source"],
            "estimated_speech_seconds": plan["estimated_speech_seconds"],
            "warnings": plan["warnings"],
        }

    return {
        "title": title,
        "style": args.style,
        "language": language,
        "target_seconds": target_seconds,
        "pacing_mode": pacing_mode,
        "speed": speed,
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


def render_to_output(project: dict, output_dir: Path, *, quiet: bool = False) -> dict:
    """Render the project using AI Reels Studio engine and save artifacts."""
    import engine
    import projects

    output_dir.mkdir(parents=True, exist_ok=True)
    plan_meta = project.pop("_plan_meta", {})

    def progress(done: int, total: int) -> None:
        if not quiet:
            print(f"[render] step {done}/{total}", flush=True)

    with tempfile.TemporaryDirectory(prefix="kaggle-reels-") as tmp:
        work = Path(tmp)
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


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--topic", default="", help="Topic/prompt for AI Director script generation.")
    parser.add_argument("--script", default="", help="Full narration script (newline-separated scenes).")
    parser.add_argument("--script-file", default="", help="Path to a text file containing the script.")
    parser.add_argument("--title", default="", help="Video title.")
    parser.add_argument("--audience", default="general", help="Target audience for AI Director.")
    parser.add_argument("--style", default="cinematic", choices=["cinematic", "minimal", "neon", "bold"])
    parser.add_argument("--language", default="en", choices=["en", "bn"])
    parser.add_argument("--duration", type=int, default=20, help="Target/max duration in seconds (1-240).")
    parser.add_argument("--pacing", default="natural", choices=["natural", "exact"])
    parser.add_argument("--speed", type=int, default=0, help="Speech speed adjustment (-30 to 40).")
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
    parser.add_argument("--llm-base-url", default="", help="Optional OpenAI-compatible local LLM URL (e.g. http://127.0.0.1:11434/v1).")
    parser.add_argument("--llm-model", default="", help="Optional LLM model ID served at --llm-base-url.")
    parser.add_argument("--output", type=Path, default=Path("/kaggle/working/output") if Path("/kaggle/working").is_dir() else Path("./kaggle_output"))
    parser.add_argument("--auto-setup", action="store_true", help="Install ffmpeg, espeak, and fonts via apt-get if missing.")
    parser.add_argument("--quiet", action="store_true")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    ensure_tools(auto_setup=args.auto_setup)
    project = build_project_spec(args)
    report = render_to_output(project, args.output.resolve(), quiet=args.quiet)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
