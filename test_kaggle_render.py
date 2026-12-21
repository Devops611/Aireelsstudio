"""Tests for scripts/kaggle_render.py single-command Kaggle video pipeline."""
import json
import pathlib
import tempfile
import unittest
from unittest import mock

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


if __name__ == "__main__":
    unittest.main()
