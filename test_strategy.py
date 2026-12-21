import unittest,sqlite3,tempfile
import publishing,studio_analytics,strategy
class StrategyTest(unittest.TestCase):
 def test_plan(self):
  with tempfile.TemporaryDirectory() as d:
   db=lambda:sqlite3.connect(d+'/test.db'); publishing.init(db);studio_analytics.init(db)
   with db() as c:c.execute('INSERT INTO publish_jobs VALUES(?,?,?,?,?,?,?,?)',('j','u','p','youtube','{"title":"Test"}',0,'published',''))
   studio_analytics.record(db,'u','j',{'views':100})
   x=dict(topic='AI',start='2026-12-15',providers=['youtube','twitter'],days=30,language='bn')
   r=strategy.generate(db,'u',x);self.assertEqual(len(r['items']),30);self.assertEqual(r['evidence'][0]['views'],100);self.assertEqual(r['items'][1]['provider'],'twitter');self.assertEqual(strategy.generate(db,'other',x)['evidence'],[])
   with self.assertRaises(ValueError):strategy.generate(db,'u',dict(x,days=31))
