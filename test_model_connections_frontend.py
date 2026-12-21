"""Actual v2.4 frontend state contracts; provider calls use controlled doubles."""
from pathlib import Path
import shutil
import subprocess
import unittest


class ModelConnectionsClient(unittest.TestCase):
    def test_model_connections_roles_secrets_routes_and_generation(self):
        if not shutil.which('node'):
            self.skipTest('Node is required for the JavaScript state-contract check')
        result = subprocess.run(['node', 'tests/model_connections_client.cjs'],
                                cwd=Path(__file__).parent, capture_output=True,
                                text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
