"""Execute publishing/connection state contracts in Node with a DOM double."""
from pathlib import Path
import shutil
import subprocess
import unittest


class PublishingClient(unittest.TestCase):
    def test_state_and_request_contracts(self):
        if not shutil.which('node'):
            self.skipTest('Node is required for the JavaScript state-contract check')
        result = subprocess.run(['node', 'tests/publishing_client.cjs'], cwd=Path(__file__).parent,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
