"""Tests for the Senior Content Creator Library."""
import unittest

import creator_library
import projects
import voice


class CreatorLibraryTests(unittest.TestCase):
    def test_catalog_contains_all_five_pillars_and_recipes(self):
        data = creator_library.catalog()
        for key in ("recipes", "scripts", "scenes", "looks", "sounds", "captions"):
            self.assertIn(key, data)
            self.assertGreaterEqual(len(data[key]), 3)

    def test_every_recipe_uses_valid_styles_voices_and_captions(self):
        data = creator_library.catalog()
        for recipe in data["recipes"]:
            edits = recipe["edits"]
            self.assertIn(edits["style"], projects.STYLES)
            self.assertIn(edits["language"], ("en", "bn"))
            self.assertIn(edits["captions"], ("karaoke", "phrase", "off"))
            self.assertIn(edits["voice_name"], voice.NEURAL_VOICES)
            self.assertGreaterEqual(edits["speed"], -30)
            self.assertLessEqual(edits["speed"], 30)
            self.assertGreaterEqual(len(edits["wan_prompts"]), 1)
            self.assertTrue(edits["script"].strip())

    def test_resolve_recipe_rejects_unknown_id(self):
        with self.assertRaises(ValueError):
            creator_library.resolve_recipe("does_not_exist")


if __name__ == "__main__":
    unittest.main()
