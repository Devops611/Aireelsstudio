"""Tests for ai_assistant.py auto-detection and Studio AI chat editing."""
import json
import unittest

import ai_assistant
import voice


class AiAssistantTests(unittest.TestCase):
    def test_auto_detect_wan_video_server(self):
        def fake_get(url, headers, timeout=8):
            if url.endswith("/health"):
                return {
                    "ok": True,
                    "ready": True,
                    "model": "Wan-AI/Wan2.2-TI2V-5B-Diffusers",
                    "gpus": 2,
                    "strategy": "balanced",
                }
            return None

        res = ai_assistant.auto_detect("https://demo.trycloudflare.com/", http_get=fake_get)
        self.assertEqual(res["kind"], "video")
        self.assertEqual(res["adapter"], "wan")
        self.assertEqual(res["selected_model"], "Wan-AI/Wan2.2-TI2V-5B-Diffusers")
        self.assertEqual(res["gpus"], 2)

    def test_auto_detect_openai_compatible(self):
        def fake_get(url, headers, timeout=8):
            if url.endswith("/v1/models"):
                return {"data": [{"id": "qwen2.5:7b"}, {"id": "llama-3.3-70b"}]}
            return None

        res = ai_assistant.auto_detect("https://my-llm.example.com", http_get=fake_get)
        self.assertEqual(res["kind"], "llm")
        self.assertEqual(res["adapter"], "openai")
        self.assertEqual(res["base_url"], "https://my-llm.example.com/v1")
        self.assertEqual(res["selected_model"], "qwen2.5:7b")
        self.assertEqual(len(res["models"]), 2)

    def test_auto_detect_ollama(self):
        def fake_get(url, headers, timeout=8):
            if url.endswith("/api/tags"):
                return {"models": [{"name": "qwen2.5:14b"}]}
            return None

        res = ai_assistant.auto_detect("http://127.0.0.1:11434", http_get=fake_get)
        self.assertEqual(res["kind"], "llm")
        self.assertEqual(res["adapter"], "ollama")
        self.assertEqual(res["selected_model"], "qwen2.5:14b")

    def test_auto_detect_blocks_metadata_endpoint(self):
        with self.assertRaises(ValueError):
            ai_assistant.auto_detect("http://169.254.169.254/latest/meta-data")

    def test_chat_returns_structured_edits(self):
        def fake_post(url, payload, headers, timeout=90):
            return {
                "choices": [{
                    "message": {
                        "content": json.dumps({
                            "reply": "Here is your updated 2-scene cinematic script.",
                            "edits": {
                                "title": "AI Future",
                                "style": "cinematic",
                                "script": "AI is changing filmmaking.\nStart creating today.",
                            },
                        })
                    }
                }]
            }

        res = ai_assistant.chat(
            messages=[{"role": "user", "content": "Write a 2-scene reel about AI"}],
            context={"title": "Old Title"},
            base_url="https://my-llm.example.com/v1",
            model="qwen2.5:7b",
            adapter="openai",
            http_post=fake_post,
        )
        self.assertIn("updated 2-scene", res["reply"])
        self.assertEqual(res["edits"]["title"], "AI Future")
        self.assertEqual(res["edits"]["style"], "cinematic")

    def test_chat_wan_video_queues_job(self):
        def fake_post(url, payload, headers, timeout=30):
            self.assertTrue(url.endswith("/generate"))
            return {"id": "abc123", "filename": "scene_001.mp4", "status": "queued"}

        res = ai_assistant.chat(
            messages=[{"role": "user", "content": "Neon city drone shot at night"}],
            base_url="https://wan.trycloudflare.com",
            model="Wan-AI/Wan2.2-TI2V-5B-Diffusers",
            adapter="wan",
            http_post=fake_post,
        )
        self.assertEqual(res["video_job"]["filename"], "scene_001.mp4")
        self.assertEqual(res["video_job"]["server_url"], "https://wan.trycloudflare.com")

    def test_video_category_guidance_injected_in_prompt(self):
        captured = {}

        def fake_post(url, payload, headers, timeout=90):
            captured["system"] = payload["messages"][0]["content"]
            return {
                "choices": [{
                    "message": {
                        "content": json.dumps({
                            "reply": "Documentary draft ready.",
                            "edits": {
                                "style": "cinematic",
                                "speed": -5,
                                "voice_name": "en-US-AndrewNeural",
                                "wan_prompts": ["Slow aerial drone shot over foggy mountains, golden hour"],
                            },
                        })
                    }
                }]
            }

        res = ai_assistant.chat(
            messages=[{"role": "user", "content": "Make a short documentary intro"}],
            context={"category": "documentary"},
            base_url="https://my-llm.example.com/v1",
            model="qwen2.5:7b",
            adapter="openai",
            http_post=fake_post,
        )
        self.assertIn("Documentary", captured["system"])
        self.assertEqual(res["edits"]["voice_name"], "en-US-AndrewNeural")
        self.assertEqual(len(res["edits"]["wan_prompts"]), 1)

    def test_resolve_edge_voice_supports_named_and_fallback(self):
        self.assertEqual(voice.resolve_edge_voice("en", "male", "en-US-AndrewNeural"), "en-US-AndrewNeural")
        self.assertEqual(voice.resolve_edge_voice("bn", "female", "bn-IN-TanishaaNeural"), "bn-IN-TanishaaNeural")
        self.assertEqual(voice.resolve_edge_voice("en", "female", "unknown-voice"), "en-US-JennyNeural")
        self.assertEqual(voice.resolve_edge_voice("bn", "male", None), "bn-BD-PradeepNeural")


if __name__ == "__main__":
    unittest.main()
