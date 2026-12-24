"""Real end-to-end integration tests for AI -> Render -> YouTube Schedule flow."""
import os
import pathlib
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from unittest import mock

import ai_assistant
import billing
import projects
import publishing
import render_queue
import social


def make_db(path: pathlib.Path):
    @contextmanager
    def connect():
        conn = sqlite3.connect(str(path))
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()
    return connect


class AiToYouTubeFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.db = make_db(self.root / "studio.db")
        self.uid = "a" * 32
        with self.db() as c:
            c.execute("CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, role TEXT)")
            c.execute("INSERT INTO users VALUES(?, 'owner')", (self.uid,))
        billing.init(self.db)
        render_queue.init(self.db)
        social.init(self.db)
        publishing.init(self.db)
        billing.ensure_account(self.db, self.uid)

    def tearDown(self):
        self.tmp.cleanup()

    def test_system_status_reports_real_readiness_without_faking(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ENABLE_LIVE_PUBLISH", None)
            st = ai_assistant.system_status(self.db, self.uid)
        self.assertIn("tools", st)
        self.assertIn("render_worker", st)
        self.assertIn("youtube", st)
        self.assertFalse(st["youtube"]["connected"])
        self.assertFalse(st["youtube"]["live_publish_enabled"])
        self.assertFalse(st["youtube"]["live_ready"])

    def test_create_video_queues_real_render_job_with_pro_fields(self):
        scenes = [
            "In 2026, solo creators direct cinema from a laptop.",
            "Watch how every frame and voice aligns automatically.",
        ]
        job = projects.submit(self.db, self.root, self.uid, {
            "title": "YouTube 16:9 Pro Test",
            "script": "\n".join(scenes),
            "style": "cinematic",
            "language": "en",
            "target_seconds": 30,
            "pacing_mode": "natural",
            "speed": -5,
            "voice_provider": "edge",
            "voice_gender": "male",
            "voice_name": "en-US-AndrewNeural",
            "caption_mode": "karaoke",
            "aspect_ratio": "16:9",
            "music_mood": "epic",
            "music": True,
            "sfx": True,
            "scenes": scenes,
            "storyboard": [
                {"narration": scenes[0], "transition": "fade", "visual": "orbit", "duration": 0},
                {"narration": scenes[1], "transition": "zoom", "visual": "orbit", "duration": 0},
            ],
        })
        self.assertEqual(job["status"], "queued")
        self.assertEqual(job["aspect_ratio"], "16:9")
        self.assertEqual(job["voice_name"], "en-US-AndrewNeural")
        self.assertEqual(job["music_mood"], "epic")
        fetched = render_queue.get_job(self.db, self.uid, job["id"])
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched["id"], job["id"])

    def test_schedule_youtube_saves_real_draft_with_honest_missing_steps(self):
        pid = "b" * 32
        pdir = self.root / self.uid / "projects" / pid
        pdir.mkdir(parents=True)
        (pdir / "video.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ENABLE_LIVE_PUBLISH", None)
            res = ai_assistant.schedule_youtube(self.db, self.root, self.uid, self.uid, {
                "project": pid,
                "title": "My Scheduled AI Video",
                "youtube": {
                    "title": "My Scheduled AI Video",
                    "description": "Created in AI Reels Studio.",
                    "hashtags": "#ai #reels",
                    "visibility": "private",
                    "schedule_at": "2026-12-26T14:00:00Z",
                },
                "consent": False,
            })
        self.assertEqual(res["mode"], "draft")
        self.assertFalse(res["live_ready"])
        self.assertEqual(len(res["job_ids"]), 1)
        self.assertIn("missing", res)
        self.assertTrue(any("YouTube" in m for m in res["missing"]))
        jobs = publishing.list_jobs(self.db, self.uid)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["provider"], "youtube")
        self.assertEqual(jobs[0]["status"], "draft")

    def test_publishing_optimize_preserves_landscape_youtube_size(self):
        captured = {}

        def fake_run(cmd, **kwargs):
            captured["cmd"] = cmd

        with mock.patch.object(publishing, "media_info", return_value={"width": 1920, "height": 1080, "audio_codec": "aac"}):
            with mock.patch("subprocess.run", side_effect=fake_run):
                publishing.optimize(self.root / "in.mp4", self.root / "out.mp4")
        joined = " ".join(captured["cmd"])
        self.assertIn("scale=1920:1080", joined)
        self.assertIn("pad=1920:1080", joined)


if __name__ == "__main__":
    unittest.main()
