"""Run actual style-library and Creator scripts with controlled DOM/requests."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import unittest


class StyleLibraryClient(unittest.TestCase):
    def test_catalog_scene_selection_and_stale_request_contracts(self):
        if not shutil.which('node'):
            self.skipTest('Node is required for the JavaScript UI contract check')
        result = subprocess.run(
            ['node', 'tests/style_library_client.cjs'], cwd=Path(__file__).parent,
            capture_output=True, text=True, timeout=60,
            env={**os.environ, 'PYTHON': sys.executable},
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
