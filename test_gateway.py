import tempfile,os,unittest
from pathlib import Path
import gateway as g
from unittest.mock import patch
class Auth(unittest.TestCase):
 def test_accounts(self):
  with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {'DATABASE_URL':''}):
   g.DB=Path(d)/'test.sqlite'; g.init(); a=g.register('a@example.com','password-12345'); b=g.register('b@example.com','password-12345'); self.assertNotEqual(a,b); self.assertEqual(g.login('a@example.com','password-12345'),a); self.assertEqual(g.lookup(g.session(a)),a); self.assertIsNone(g.lookup('invalid')); self.assertRaises(ValueError,g.login,'a@example.com','wrong'); self.assertRaises(ValueError,g.register,'bad','short')
if __name__=='__main__': unittest.main()
