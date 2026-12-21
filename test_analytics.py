import unittest,sqlite3,tempfile
import publishing,studio_analytics as a
class AnalyticsTest(unittest.TestCase):
 def test_metrics(self):
  with tempfile.TemporaryDirectory() as d:
   db=lambda:sqlite3.connect(d+'/test.db'); publishing.init(db);a.init(db)
   with db() as c:c.execute('INSERT INTO publish_jobs VALUES(?,?,?,?,?,?,?,?)',('j','u','p','youtube','{}',0,'uploaded_private',''))
   a.record(db,'u','j',{'views':100,'likes':8,'comments':2});r=a.report(db,'u');self.assertEqual(r['interaction_rate'],10);self.assertIsNone(r['totals']['shares']);self.assertEqual(a.report(db,'other')['measured_jobs'],0)
   with self.assertRaises(ValueError):a.record(db,'other','j',{'views':1})
   with self.assertRaises(ValueError):a.record(db,'u','j',{'views':-1})
