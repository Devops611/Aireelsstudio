"""Actual authoring scripts under a controlled DOM; not browser pixel evidence."""
import subprocess
import unittest
from pathlib import Path


class WorkbenchFrontend(unittest.TestCase):
    def test_integrated_authoring_drafts_media_and_roles(self):
        result = subprocess.run(['node', 'tests/workbench_client.cjs'],
                                cwd=Path(__file__).parent, capture_output=True,
                                text=True, timeout=35)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
