"""Actual v2.3 UI scripts with a DOM double and the real local fit-report helper."""
from pathlib import Path
import shutil
import subprocess
import unittest


class PacingClient(unittest.TestCase):
    def test_pacing_state_and_payload_contracts(self):
        if not shutil.which('node'):
            self.skipTest('Node is required for the JavaScript state-contract check')
        result = subprocess.run(['node', 'tests/pacing_client.cjs'], cwd=Path(__file__).parent,
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
