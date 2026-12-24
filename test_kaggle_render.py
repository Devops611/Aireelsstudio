"""Tests for scripts/kaggle_render.py single-command Kaggle video pipeline."""
import io
import json
import os
import pathlib
import tempfile
import unittest
from unittest import mock

import director
import engine
from scripts import kaggle_render


class KaggleRenderTests(unittest.TestCase):
    def test_topic_builds_valid_director_spec_with_music_and_sfx(self):
        args = kaggle_render.parse_args([
            "--topic", "AI Video Automation",
            "--language", "en",
            "--duration", "20",
            "--pacing", "natural",
            "--style", "cinematic",
        ])
        spec = kaggle_render.build_project_spec(args)
        self.assertEqual(spec["style"], "cinematic")
        self.assertEqual(spec["language"], "en")
        self.assertEqual(spec["pacing_mode"], "natural")
        self.assertTrue(spec["music"])
        self.assertTrue(spec["sfx"])
        self.assertGreaterEqual(len(spec["scenes"]), 1)
        self.assertEqual(len(spec["scenes"]), len(spec["storyboard"]))

    def test_bengali_script_builds_valid_spec(self):
        args = kaggle_render.parse_args([
            "--title", "বাংলা ডেমো",
            "--script", "একটি সুন্দর ধারণা দিয়ে শুরু করুন।\nতারপর ভিডিও তৈরি করুন।",
            "--language", "bn",
            "--duration", "15",
        ])
        spec = kaggle_render.build_project_spec(args)
        self.assertEqual(spec["language"], "bn")
        self.assertEqual(len(spec["scenes"]), 2)
        self.assertEqual(spec["title"], "বাংলা ডেমো")

    def test_render_to_output_writes_mp4_srt_and_report(self):
        args = kaggle_render.parse_args([
            "--topic", "Kaggle Cloud Render",
            "--duration", "15",
            "--quiet",
        ])
        spec = kaggle_render.build_project_spec(args)

        def fake_render(project, work_dir, styles, progress):
            progress(1, 2)
            (work_dir / "video.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
            (work_dir / "captions.srt").write_text("1\n00:00:00,000 --> 00:00:02,000\nKaggle\n", encoding="utf-8")
            project["visual_sync"] = {"scene_count": len(project["scenes"]), "status": "ok"}
            progress(2, 2)

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = pathlib.Path(tmp) / "out"
            with mock.patch.object(engine, "render_video", side_effect=fake_render):
                report = kaggle_render.render_to_output(spec, out_dir, quiet=True)
            self.assertTrue((out_dir / "video.mp4").is_file())
            self.assertTrue((out_dir / "captions.srt").is_file())
            self.assertTrue((out_dir / "render_report.json").is_file())
            saved = json.loads((out_dir / "render_report.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["visual_sync"]["scene_count"], len(spec["scenes"]))
            self.assertEqual(report["outputs"]["video_mp4"], str(out_dir / "video.mp4"))

    def test_ensure_tools_reports_missing(self):
        with mock.patch("shutil.which", return_value=None):
            with self.assertRaises(RuntimeError) as ctx:
                kaggle_render.ensure_tools(auto_setup=False)
            self.assertIn("ffmpeg", str(ctx.exception))
            self.assertIn("espeak", str(ctx.exception))

    def test_configure_llm_env_sets_openai_model_and_base_url(self):
        args = kaggle_render.parse_args([
            "--llm-provider", "openrouter",
            "--llm-model", "anthropic/claude-3.5-sonnet",
            "--llm-api-key", "test-key-not-real",
        ])
        with mock.patch.dict(os.environ, {}, clear=True):
            info = kaggle_render.configure_llm_env(args)
            self.assertEqual(info["provider"], "openrouter")
            self.assertEqual(os.environ["OPENAI_BASE_URL"], "https://openrouter.ai/api/v1")
            self.assertEqual(os.environ["OPENAI_MODEL"], "anthropic/claude-3.5-sonnet")
            self.assertEqual(os.environ["OPENAI_API_KEY"], "test-key-not-real")

    def test_director_ai_uses_custom_base_url_and_openai_model(self):
        captured = {}

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, _limit):
                return json.dumps({
                    "choices": [{
                        "message": {
                            "content": json.dumps({
                                "scenes": [{
                                    "narration": "AI video creation starts with a clear story.",
                                    "transition": "fade",
                                    "visual": "orbit",
                                    "visual_kind": "video",
                                    "headline": "Clear Story",
                                }]
                            })
                        }
                    }]
                }).encode("utf-8")

        def fake_urlopen(req, timeout=0):
            captured["url"] = req.full_url
            captured["body"] = json.loads(req.data.decode("utf-8"))
            captured["auth"] = req.get_header("Authorization")
            return FakeResp()

        env = {
            "OPENAI_BASE_URL": "http://127.0.0.1:11434/v1",
            "OPENAI_MODEL": "qwen2.5:7b",
            "OPENAI_API_KEY": "local-kaggle",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                plan = director.plan({
                    "topic": "AI Video",
                    "language": "en",
                    "target_seconds": 15,
                    "pacing_mode": "natural",
                    "provider": "ai",
                })
        self.assertEqual(captured["url"], "http://127.0.0.1:11434/v1/chat/completions")
        self.assertEqual(captured["body"]["model"], "qwen2.5:7b")
        self.assertEqual(captured["auth"], "Bearer local-kaggle")
        self.assertEqual(len(plan["scenes"]), 1)

    def test_long_video_topic_splits_into_chapters(self):
        args = kaggle_render.parse_args([
            "--topic", "Complete Guide to AI Video Production",
            "--duration", "500",
            "--language", "en",
        ])
        chapters = kaggle_render.build_chapter_specs(args)
        self.assertEqual(len(chapters), 3)
        self.assertEqual(sum(c["target_seconds"] for c in chapters), 500)
        for chap in chapters:
            self.assertLessEqual(chap["target_seconds"], 240)
            self.assertLessEqual(len(chap["scenes"]), 40)

    def test_merge_srt_files_offsets_timestamps(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            s1 = root / "c1.srt"
            s2 = root / "c2.srt"
            out = root / "merged.srt"
            s1.write_text("1\n00:00:00,000 --> 00:00:02,500\nFirst line\n", encoding="utf-8")
            s2.write_text("1\n00:00:01,000 --> 00:00:03,000\nSecond line\n", encoding="utf-8")
            kaggle_render.merge_srt_files([s1, s2], [10.0, 5.0], out)
            content = out.read_text(encoding="utf-8")
            self.assertIn("00:00:00,000 --> 00:00:02,500", content)
            self.assertIn("00:00:11,000 --> 00:00:13,000", content)
            self.assertIn("2\n00:00:11,000 --> 00:00:13,000\nSecond line", content)

    def test_discover_media_files_natural_sort(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = pathlib.Path(tmp)
            for name in ("scene_10.mp4", "scene_2.png", "scene_1.mp4", "notes.txt"):
                (folder / name).write_bytes(b"data")
            found = [p.name for p in kaggle_render.discover_media_files(folder)]
            self.assertEqual(found, ["scene_1.mp4", "scene_2.png", "scene_10.mp4"])


if __name__ == "__main__":
    unittest.main()
