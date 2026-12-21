"""Account-owned brand profiles and campaign grouping; not shared tenancy."""
import json,uuid,re
from contextlib import closing

def init(db):
 with closing(db()) as c, c:
  c.execute('BEGIN IMMEDIATE')
  c.execute('CREATE TABLE IF NOT EXISTS brands(id TEXT PRIMARY KEY, uid TEXT NOT NULL, profile TEXT NOT NULL)')

def create(db,uid,x):
 p={k:str(x.get(k,'')).strip()[:300] for k in ('name','client','voice','audience','font','color','topic')}
 if not p['name'] or not re.fullmatch(r'#[0-9a-fA-F]{6}',p['color']):raise ValueError('Name and hex color required')
 bid=uuid.uuid4().hex
 with closing(db()) as c,c:c.execute('INSERT INTO brands VALUES(?,?,?)',(bid,uid,json.dumps(p)))
 return bid

def get(db,uid,bid):
 with closing(db()) as c:r=c.execute('SELECT profile FROM brands WHERE uid=? AND id=?',(uid,bid)).fetchone()
 if not r:raise ValueError('Brand unavailable')
 return json.loads(r[0])

def listing(db,uid):
 with closing(db()) as c:
  rows=c.execute('SELECT id,profile FROM brands WHERE uid=?',(uid,)).fetchall()
  campaigns=[json.loads(r[0]) for r in c.execute('SELECT config FROM campaigns WHERE uid=?',(uid,))]
 return [dict(id=i,**json.loads(p),campaigns=sum(x.get('brand_id')==i for x in campaigns)) for i,p in rows]
