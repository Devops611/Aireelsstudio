"""Production review and selected-render binding using actual frontend scripts."""
import shutil
import subprocess
import unittest
from pathlib import Path


class StudioReviewClient(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node is required for frontend contracts')
    def test_production_checks_and_edited_preview_binding(self):
        result = subprocess.run(['node', 'tests/studio_review_client.cjs'],
                                cwd=Path(__file__).parent, capture_output=True,
                                text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
