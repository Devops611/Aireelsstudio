"""Account-scoped campaign batches; explicit approval, no live posting."""
import json,uuid,time
import strategy, brand

def init(db):
 with db() as c:
  c.execute('BEGIN IMMEDIATE')
  c.execute('CREATE TABLE IF NOT EXISTS campaigns(id TEXT PRIMARY KEY,uid TEXT,config TEXT,status TEXT,created INTEGER)')
  c.execute('CREATE TABLE IF NOT EXISTS campaign_tasks(campaign TEXT,task TEXT UNIQUE)')

def create(db,uid,x, *, generate=None, model_source=None, check_current=None):
 name=str(x['name']).strip()[:120]; goal=str(x.get('goal','')).strip()[:200]; limit=int(x.get('limit',7)); days=int(x.get('days',7))
 if not name or not 1<=days<=limit<=30: raise ValueError('Invalid campaign limits')
 bid=x.get('brand_id','')
 if bid:
  profile=brand.get(db,uid,bid); x={**x,'voice':profile['voice'],'audience':profile['audience']}
 plan=strategy.generate(db,uid,x,generate=generate,model_source=model_source,check_current=check_current); cid=uuid.uuid4().hex
 config=dict(brand_id=bid,name=name,goal=goal,limit=limit,items=plan['items'],voice=plan['brand_voice'],target_views=max(0,int(x.get('target_views',0))))
 with db() as c:
  c.execute('BEGIN IMMEDIATE')
  if check_current is not None: check_current(c)
  c.execute('INSERT INTO campaigns VALUES(?,?,?,?,?)',(cid,uid,json.dumps(config),'active',int(time.time())))
 return cid

def action(db,uid,cid,op):
 with db() as c:
  c.execute('BEGIN IMMEDIATE'); r=c.execute('SELECT config,status FROM campaigns WHERE id=? AND uid=?',(cid,uid)).fetchone()
  if not r:raise ValueError('Campaign unavailable')
  config,status=json.loads(r[0]),r[1]
  if op=='dispatch' and status=='active':
   used=c.execute('SELECT count(*) FROM campaign_tasks WHERE campaign=?',(cid,)).fetchone()[0]; items=config['items'][used:used+7]
   active=c.execute("SELECT count(*) FROM agent_tasks WHERE uid=? AND status NOT IN ('done','cancelled')",(uid,)).fetchone()[0]
   if not items or active+len(items)>14:raise ValueError('No remaining items or active task limit reached')
   for item in items:
    tid=uuid.uuid4().hex;c.execute('INSERT INTO agent_tasks VALUES(?,?,?,?,?,?,?)',(tid,uid,json.dumps(item),'approval','','Campaign: '+config['name'],int(time.time())));c.execute('INSERT INTO campaign_tasks VALUES(?,?)',(cid,tid))
  elif (status,op) in [('active','pause'),('paused','resume'),('active','cancel'),('paused','cancel')]:
   c.execute('UPDATE campaigns SET status=? WHERE id=? AND uid=?',({'pause':'paused','resume':'active','cancel':'cancelled'}[op],cid,uid))
   if op=='cancel':c.execute("UPDATE agent_tasks SET status='cancelled' WHERE uid=? AND status='approval' AND id IN (SELECT task FROM campaign_tasks WHERE campaign=?)",(uid,cid))
  else:raise ValueError('Invalid campaign action')

def listing(db,uid):
 with db() as c:
  out=[]
  for cid,config,status in c.execute('SELECT id,config,status FROM campaigns WHERE uid=? ORDER BY created DESC',(uid,)):
   config=json.loads(config); tasks=c.execute('SELECT a.id,a.status,a.project FROM agent_tasks a JOIN campaign_tasks t ON t.task=a.id WHERE t.campaign=? AND a.uid=?',(cid,uid)).fetchall()
   out.append(dict(id=cid,status=status,config=config,dispatched=len(tasks),counts={s:sum(t[1]==s for t in tasks) for s in set(t[1] for t in tasks)}))
  return out
