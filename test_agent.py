import unittest,tempfile,sqlite3
from pathlib import Path
import agent,publishing,studio_analytics
class AgentTest(unittest.TestCase):
 def test_approval(self):
  with tempfile.TemporaryDirectory() as d:
   db=lambda:sqlite3.connect(d+'/db');publishing.init(db);studio_analytics.init(db);agent.init(db)
   ids=agent.create(db,'a',dict(topic='AI',start='2026-12-15',providers=['youtube'],days=2));self.assertEqual(len(ids),2);self.assertEqual(agent.list_tasks(db,'b'),[])
   with self.assertRaises(ValueError):agent.action(db,Path(d),None,'b',ids[0],'cancel')
   agent.action(db,Path(d),None,'a',ids[0],'cancel');self.assertEqual(next(t for t in agent.list_tasks(db,'a') if t['id']==ids[0])['status'],'cancelled')
   with self.assertRaises(ValueError):agent.create(db,'a',dict(topic='AI',start='2026-12-15',providers=['youtube'],days=8))

class AgentQuotaRecovery(unittest.TestCase):
 def test_rejected_render_can_be_approved_again(self):
  with tempfile.TemporaryDirectory() as d:
   db=lambda:sqlite3.connect(d+'/db')
   publishing.init(db);studio_analytics.init(db);agent.init(db)
   ids=agent.create(db,'a',dict(topic='AI',start='2026-12-15',providers=['youtube'],days=1))
   def reject(owner,spec,key):raise ValueError('Active job limit reached')
   agent.action(db,Path(d),None,'a',ids[0],'render',submit=reject)
   task=agent.list_tasks(db,'a')[0]
   self.assertEqual(task['status'],'approval')
   self.assertIn('Active job limit',task['detail'])
   agent.action(db,Path(d),None,'a',ids[0],'render',submit=lambda *args:{'id':'b'*32})
   self.assertEqual(agent.list_tasks(db,'a')[0]['status'],'rendering')
