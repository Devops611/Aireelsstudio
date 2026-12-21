import unittest,tempfile,sqlite3
import campaign,agent,publishing,studio_analytics
class CampaignTest(unittest.TestCase):
 def test_lifecycle(self):
  with tempfile.TemporaryDirectory() as d:
   db=lambda:sqlite3.connect(d+'/db')
   for m in (publishing,studio_analytics,agent,campaign):m.init(db)
   cid=campaign.create(db,'a',dict(name='Launch',topic='AI',start='2026-12-15',providers=['youtube'],days=8,limit=8))
   self.assertEqual(campaign.listing(db,'b'),[])
   with self.assertRaises(ValueError):campaign.action(db,'b',cid,'dispatch')
   campaign.action(db,'a',cid,'dispatch');self.assertEqual(len(agent.list_tasks(db,'a')),7)
   campaign.action(db,'a',cid,'pause')
   with self.assertRaises(ValueError):campaign.action(db,'a',cid,'dispatch')
   campaign.action(db,'a',cid,'resume');campaign.action(db,'a',cid,'dispatch');self.assertEqual(len(agent.list_tasks(db,'a')),8)
   with self.assertRaises(ValueError):campaign.action(db,'a',cid,'dispatch')
   campaign.action(db,'a',cid,'cancel');self.assertEqual(campaign.listing(db,'a')[0]['counts'],{'cancelled':8})
