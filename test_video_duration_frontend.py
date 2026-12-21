"""Run actual v2.2 browser state/request contracts with a small Node DOM double."""
from pathlib import Path
import shutil
import subprocess
import unittest


class VideoDurationClient(unittest.TestCase):
    def test_complete_script_and_custom_duration_contracts(self):
        if not shutil.which('node'):
            self.skipTest('Node is required for the JavaScript state-contract check')
        result = subprocess.run(['node', 'tests/video_duration_client.cjs'], cwd=Path(__file__).parent,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
