import unittest,tempfile,sqlite3
import brand,campaign,agent,publishing,studio_analytics
class BrandTest(unittest.TestCase):
 def test_ownership(self):
  with tempfile.TemporaryDirectory() as d:
   db=lambda:sqlite3.connect(d+'/db')
   for m in (brand,campaign,agent,publishing,studio_analytics):m.init(db)
   bid=brand.create(db,'a',dict(name='Studio',color='#123456',voice='friendly',audience='students'))
   self.assertEqual(brand.listing(db,'b'),[])
   x=dict(name='Launch',topic='AI',start='2026-12-15',providers=['youtube'],days=1,limit=1,brand_id=bid)
   with self.assertRaises(ValueError):campaign.create(db,'b',x)
   campaign.create(db,'a',x)
   self.assertEqual(brand.listing(db,'a')[0]['campaigns'],1)
   self.assertEqual(campaign.listing(db,'a')[0]['config']['voice'],'friendly')
