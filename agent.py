"""Persistent approval-first orchestration; never submits live publishing jobs."""
import json,time,uuid,http.client
import strategy,publishing

def init(db,recover=True):
 with db() as c:
  c.execute('BEGIN IMMEDIATE')
  c.execute('CREATE TABLE IF NOT EXISTS agent_tasks(id TEXT PRIMARY KEY,uid TEXT,plan TEXT,status TEXT,project TEXT,detail TEXT,created INTEGER)')
  if recover: c.execute("UPDATE agent_tasks SET status='review',detail='Interrupted operation; inspect projects and drafts before continuing' WHERE status IN ('dispatching','drafting')")
def list_tasks(db,uid):
 with db() as c:return [dict(zip(('id','plan','status','project','detail','created'),(r[0],json.loads(r[1]),*r[2:]))) for r in c.execute('SELECT id,plan,status,project,detail,created FROM agent_tasks WHERE uid=? ORDER BY created DESC,id DESC',(uid,))]
def create(db,uid,x, *, generate=None, model_source=None, check_current=None):
 if not 1<=int(x.get('days',1))<=7:raise ValueError('Agent run limited to seven videos')
 x=dict(x,days=int(x.get('days',1))); plan=strategy.generate(db,uid,x,generate=generate,model_source=model_source,check_current=check_current); ids=[]
 with db() as c:
  c.execute('BEGIN IMMEDIATE')
  if check_current is not None: check_current(c)
  if c.execute("SELECT count(*) FROM agent_tasks WHERE uid=? AND status NOT IN ('done','cancelled')",(uid,)).fetchone()[0]+len(plan['items'])>14:raise ValueError('Active task limit reached')
  for item in plan['items']:
   jid=uuid.uuid4().hex;ids.append(jid);c.execute('INSERT INTO agent_tasks VALUES(?,?,?,?,?,?,?)',(jid,uid,json.dumps(item),'approval','','Strategy prepared; awaiting render approval',int(time.time())))
 return ids
def action(db,root,worker,uid,jid,op,submit=None):
 with db() as c:
  c.execute('BEGIN IMMEDIATE');r=c.execute('SELECT plan,status,project FROM agent_tasks WHERE uid=? AND id=?',(uid,jid)).fetchone()
  if not r:raise ValueError('Task unavailable')
  item,status,pid=r;item=json.loads(item)
  if op=='cancel' and status=='approval':c.execute("UPDATE agent_tasks SET status='cancelled',detail='Cancelled before rendering' WHERE id=?",(jid,));return
  if op=='render' and status=='approval':nextstatus='dispatching'
  elif op=='draft' and status=='rendering':
   if submit is not None:
    # Use the same transaction: completion must be committed before drafting.
    ready=c.execute("SELECT status FROM render_jobs WHERE uid=? AND id=?",(uid,pid)).fetchone()
    if ready:
     if ready[0]!='ready':raise ValueError('Video not ready')
    else:
     p=json.loads((root/uid/'projects'/pid/'project.json').read_text())
     if p.get('status')!='ready':raise ValueError('Video not ready')
   else:
    p=json.loads((root/uid/'projects'/pid/'project.json').read_text())
    if p['status']!='ready':raise ValueError('Video not ready')
   nextstatus='drafting'
  else:raise ValueError('Invalid task action')
  c.execute('UPDATE agent_tasks SET status=? WHERE id=?',(nextstatus,jid))
 try:
  if op=='render':
   request=dict(title=item['title'],script='\n'.join(s['narration'] for s in item['script']),storyboard=item['script'],style='cinematic',language=item['production']['language'])
   # Existing plans without a duration retain legacy automatic timing.
   if item.get('production',{}).get('duration') is not None:
    request['target_seconds']=item['production']['duration']
   request['pacing_mode']=item.get('production',{}).get('pacing_mode','exact')
   request['speed']=item.get('production',{}).get('speed',0)
   if item.get('model_source') is not None: request['model_source']=item['model_source']
   if submit is not None:
    pid=submit(uid,request,'agent:'+jid)['id']
   else:
    conn=http.client.HTTPConnection('127.0.0.1',worker(uid),timeout=30)
    try:
     conn.request('POST','/api/projects',json.dumps(request),{'Content-Type':'application/json'});res=conn.getresponse();data=json.loads(res.read())
     if res.status!=201:raise RuntimeError('Render rejected')
     pid=data['id']
    finally:conn.close()
   status='rendering';detail='Render queued; review video before creating draft'
  else:
   ids=publishing.create(db,root,uid,dict(project=pid,mode='draft',providers=[item['provider']],metadata={item['provider']:dict(title=item['title'],description=' '.join(s['narration'] for s in item['script']),hashtags=' '.join(item['hashtags']))}));status='done';detail='Publishing draft created: '+ids[0]
 except ValueError as e:
  if op=='render' and submit is not None:
   status='approval';detail=str(e)[:300]+'; resolve this and approve rendering again'
  else:status='review';detail='Operation rejected; inspect workspace before retry'
 except Exception:
  status='review';detail='Operation uncertain or failed; inspect workspace before retry'
 with db() as c:c.execute('UPDATE agent_tasks SET status=?,project=?,detail=? WHERE uid=? AND id=?',(status,pid,detail,uid,jid))
