"""Execute the workspace fetch contract with real JS; no rendered-browser claim."""
from pathlib import Path
import shutil
import subprocess
import unittest

class WorkspaceClient(unittest.TestCase):
    def test_scope_client(self):
        if not shutil.which('node'):
            self.skipTest('Node is required for the optional JavaScript contract check')
        result = subprocess.run(['node', 'tests/workspace_client.cjs'], cwd=Path(__file__).parent,
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
