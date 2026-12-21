"""Execute actual v2.5 visual editing and preview contracts with the Node DOM double."""
from pathlib import Path
import shutil
import subprocess
import unittest


class VisualClient(unittest.TestCase):
    def test_visual_direction_and_caption_report_contracts(self):
        if not shutil.which('node'):
            self.skipTest('Node is required for the JavaScript state-contract check')
        result = subprocess.run(['node', 'tests/visual_client.cjs'], cwd=Path(__file__).parent,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
