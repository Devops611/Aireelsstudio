"""Account-scoped cumulative metric snapshots; no synthetic metrics."""
import time,re,urllib.parse
import publishing
METRICS=('views','likes','comments','shares','followers','watch_seconds')
def init(db):
 with db() as c:
  c.execute('BEGIN IMMEDIATE')
  c.execute('CREATE TABLE IF NOT EXISTS metric_snapshots(uid TEXT,job TEXT,at INTEGER,source TEXT,views INTEGER,likes INTEGER,comments INTEGER,shares INTEGER,followers INTEGER,watch_seconds INTEGER,PRIMARY KEY(uid,job,at,source))')
def record(db,uid,job,values,source='manual'):
 vals=[values.get(k) for k in METRICS]
 if all(v is None for v in vals) or any(v is not None and (type(v) is not int or not 0<=v<=10**12) for v in vals):raise ValueError('Invalid metrics')
 with db() as c:
  if not c.execute("SELECT 1 FROM publish_jobs WHERE uid=? AND id=? AND status IN ('uploaded_private','published')",(uid,job)).fetchone():raise ValueError('Uploaded job required')
  c.execute('INSERT INTO metric_snapshots VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(uid,job,at,source) DO UPDATE SET views=excluded.views,likes=excluded.likes,comments=excluded.comments,shares=excluded.shares,followers=excluded.followers,watch_seconds=excluded.watch_seconds',(uid,job,int(time.time()),source,*vals))
def sync(db,uid,job):
 with db() as c:r=c.execute("SELECT result FROM publish_jobs WHERE uid=? AND id=? AND provider='youtube' AND status IN ('uploaded_private','published')",(uid,job)).fetchone()
 if not r:raise ValueError('YouTube upload required')
 u=urllib.parse.urlsplit(r[0]); vid=urllib.parse.parse_qs(u.query).get('v',[''])[0]
 if u.hostname!='www.youtube.com' or not re.fullmatch(r'[A-Za-z0-9_-]{11}',vid):raise ValueError('Invalid video ID')
 _,data=publishing.request('https://www.googleapis.com/youtube/v3/videos?part=statistics&id='+vid,publishing.access(db,uid,'youtube'))
 if not data.get('items'):raise ValueError('Video unavailable')
 s=data['items'][0]['statistics']; record(db,uid,job,{k:int(s[v]) for k,v in [('views','viewCount'),('likes','likeCount'),('comments','commentCount')] if v in s},'youtube_api')
def report(db,uid):
 jobs=publishing.list_jobs(db,uid)
 with db() as c: rows=[dict(zip(('job','at','source',*METRICS),r)) for r in c.execute('SELECT job,at,source,views,likes,comments,shares,followers,watch_seconds FROM metric_snapshots WHERE uid=? ORDER BY at,source',(uid,))]
 latest={r['job']:r for r in rows}; totals={k:sum(r[k] for r in latest.values() if r[k] is not None) if any(r[k] is not None for r in latest.values()) else None for k in METRICS[:4]}
 comparable=[r for r in latest.values() if r['views'] and r['likes'] is not None and r['comments'] is not None]
 rate=100*sum(r['likes']+r['comments'] for r in comparable)/sum(r['views'] for r in comparable) if comparable else None
 return {'jobs':jobs,'snapshots':rows,'latest':list(latest.values()),'totals':totals,'interaction_rate':rate,'measured_jobs':len(latest),'recommendation':'Review the highest-view measured videos and test similar topics.' if comparable else 'Collect comparable metrics before drawing conclusions.'}
