"""Approved destination-bound publishing with leases and no blind write retries."""
from __future__ import annotations
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
import urllib.parse
import social
from provider_common import ProviderError, ProviderTransportError, Transport
import providers_youtube
import providers_linkedin
import providers_meta

LOG=logging.getLogger('studio.publishing')
AVAILABLE={'youtube','facebook','instagram','linkedin'}
TERMINAL={'published','uploaded_private','failed','review','cancelled'}
ARTIFACT_LIMIT=500_000_000


def init(db,recover=True):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        c.executescript('''CREATE TABLE IF NOT EXISTS publish_jobs(id TEXT PRIMARY KEY,uid TEXT,project TEXT,provider TEXT,metadata TEXT,due INTEGER,status TEXT,result TEXT);
            CREATE TABLE IF NOT EXISTS publish_options(job TEXT PRIMARY KEY,settings TEXT NOT NULL,
                approved_by TEXT NOT NULL,approved_at INTEGER NOT NULL,approval_hash TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS publish_delivery(job TEXT PRIMARY KEY,checkpoint BLOB NOT NULL,
                remote_id TEXT NOT NULL,remote_url TEXT NOT NULL,detail TEXT NOT NULL,
                lease TEXT NOT NULL,lease_until DOUBLE PRECISION NOT NULL,external_write INTEGER NOT NULL,
                stage TEXT NOT NULL,attempts INTEGER NOT NULL,poll_errors INTEGER NOT NULL,
                next_poll INTEGER NOT NULL,updated INTEGER NOT NULL,created INTEGER NOT NULL,safe_retry INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS publish_requests(uid TEXT NOT NULL,request_key TEXT NOT NULL,
                payload_hash TEXT NOT NULL,jobs TEXT NOT NULL,created INTEGER NOT NULL,PRIMARY KEY(uid,request_key));
            CREATE INDEX IF NOT EXISTS publish_queue_due ON publish_jobs(status,due);
            CREATE INDEX IF NOT EXISTS publish_delivery_due ON publish_delivery(next_poll,lease_until)
        ''')
        if recover:
            # Only legacy interrupted writes have no lease/checkpoint record.
            c.execute("UPDATE publish_jobs SET status='review',result='Interrupted legacy upload. Check the remote account before creating another job.' WHERE status='uploading' AND id NOT IN (SELECT job FROM publish_delivery)")


def _json(value):return json.dumps(value,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':'))
def _hash(value):return hashlib.sha256(_json(value).encode()).hexdigest()
def _id(value):
    if not isinstance(value,str) or not re.fullmatch(r'[0-9a-f]{32}',value):raise ValueError('Invalid project or publishing identifier')
    return value


def _adapter(provider):
    if provider=='youtube':return providers_youtube
    if provider=='linkedin':return providers_linkedin
    if provider in ('facebook','instagram'):return providers_meta
    raise ProviderError('This platform upload adapter is not available in v2.1. Save a draft for later.')


def _invoke(provider,method,*args):
    fn=getattr(_adapter(provider),method)
    return fn(provider,*args) if provider in ('facebook','instagram') else fn(*args)


def _path(root,uid,pid):
    _id(uid);_id(pid);base=Path(root).resolve()/uid
    path=base/'projects'/pid/'video.mp4'
    if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(base.resolve()):raise ValueError('Completed video is unavailable')
    return path


def media_info(path):
    size=Path(path).stat().st_size
    if not 0<size<=ARTIFACT_LIMIT:raise ProviderError('This pilot accepts videos up to 500 MB.')
    try:
        raw=subprocess.check_output(['ffprobe','-v','error','-show_entries',
            'stream=codec_type,codec_name,width,height,r_frame_rate,pix_fmt,field_order,sample_rate,channels,profile,bit_rate:format=duration,format_name',
            '-of','json',str(path)],stderr=subprocess.DEVNULL,timeout=15)
        data=json.loads(raw);video=next(s for s in data['streams'] if s['codec_type']=='video')
        audio=next((s for s in data['streams'] if s['codec_type']=='audio'),{})
        rate=video.get('r_frame_rate','0/1').split('/')
        fps=float(rate[0])/float(rate[1]);duration=float(data['format']['duration'])
        if not math.isfinite(duration) or not math.isfinite(fps) or not 0<duration<=900 or fps<=0:raise ValueError()
        formats=data['format']['format_name']
        if 'mp4' not in formats.split(','):raise ValueError()
        measured_audio={name:int(audio.get(field,0)) if str(audio.get(field,0)).isdigit() else 0
            for name,field in (('audio_sample_rate','sample_rate'),('audio_channels','channels'),('audio_bit_rate','bit_rate'))}
        return {'size':size,'duration':duration,'width':int(video['width']),'height':int(video['height']),
            'fps':fps,'format':'mp4','video_codec':video['codec_name'],'audio_codec':audio.get('codec_name','none'),
            'pixel_format':video.get('pix_fmt','unknown'),'field_order':video.get('field_order','unknown'),
            'audio_profile':audio.get('profile','none'),**measured_audio}
    except (OSError,ValueError,KeyError,StopIteration,ZeroDivisionError,subprocess.SubprocessError):
        raise ProviderError('The video could not be measured as a supported MP4. Render it again before publishing.') from None


def _filehash(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):digest.update(block)
    return digest.hexdigest()


def _providers(x):
    providers=x.get('providers')
    if not isinstance(providers,list) or not 1<=len(providers)<=6 or any(p not in social.PROVIDERS for p in providers) or len(set(providers))!=len(providers):
        raise ValueError('Choose one to six distinct platforms')
    return providers


def _metadata(value):
    if not isinstance(value,dict) or len(_json(value).encode())>16000:raise ValueError('Publishing settings are too large or invalid')
    allowed={'title','description','hashtags','visibility','made_for_kids','contains_synthetic_media','share_to_feed','is_ai_generated'}
    if set(value)-allowed:raise ValueError('Unknown platform publishing settings')
    for key in ('title','description','hashtags'):
        if key in value and (not isinstance(value[key],str) or len(value[key])>6000 or '\x00' in value[key]):raise ValueError('Invalid platform text')
    for key in ('made_for_kids','contains_synthetic_media','share_to_feed','is_ai_generated'):
        if key in value and type(value[key]) is not bool:raise ValueError('Disclosure choices must be true or false')
    return dict(value)


def capabilities():
    names={'youtube':'YouTube','facebook':'Facebook Reels','instagram':'Instagram Reels','linkedin':'LinkedIn video','tiktok':'TikTok','twitter':'X / Twitter'}
    visibility={'youtube':['private','unlisted','public'],'facebook':['public'],'instagram':['public'],'linkedin':['PUBLIC','CONNECTIONS']}
    notes={'youtube':'Channel upload with processing and actual audience checks.',
        'facebook':'Facebook Page only. Reels are public; choose the Page and approve sharing.',
        'instagram':'Professional account linked to a Facebook Page. Uses Facebook Login and direct resumable media upload.',
        'linkedin':'Authenticated member only. A successful post response confirms acceptance; public URL access is not read back.',
        'tiktok':'Official OAuth connector and drafts available. Upload and required creator-consent flow remain pending.',
        'twitter':'Official OAuth connector and drafts available. Upload/post adapter and access-tier validation remain pending.'}
    return [{'provider':p,'name':names[p],'adapter_available':p in AVAILABLE,'visibilities':visibility.get(p,[]),
        'live_enabled':os.getenv('ENABLE_LIVE_PUBLISH')=='1','note':notes[p]} for p in social.PROVIDERS]


def preflight(db,root,uid,x):
    pid=_id(x.get('project'));providers=_providers(x);metadata=x.get('metadata',{});destinations=x.get('targets',{})
    if not isinstance(metadata,dict) or not isinstance(destinations,dict):raise ValueError('Provide per-platform settings and destinations')
    source=_path(root,uid,pid);media=media_info(source)
    # The worker normalizes by scaling/padding only; it never crops or truncates.
    has_audio=media['audio_codec']!='none'
    normalized={**media,'width':1080,'height':1920,'fps':30.0,'video_codec':'h264',
        'pixel_format':'yuv420p','field_order':'progressive','audio_codec':'aac' if has_audio else 'none',
        'audio_sample_rate':48000 if has_audio else 0,'audio_channels':2 if has_audio else 0,
        'audio_profile':'LC' if has_audio else 'none','audio_bit_rate':192000 if has_audio else 0}
    outputs=[]
    for provider in providers:
        issues=[];target=None;approved=None
        try:
            raw=_metadata(metadata.get(provider,{}))
            _adapter(provider)
            target=social.destination(db,uid,provider,destinations.get(provider))
            approved=_invoke(provider,'preflight',raw,target,normalized)
            if os.getenv('ENABLE_LIVE_PUBLISH')!='1':issues.append('Live publishing is disabled by the server operator.')
        except (ValueError,ProviderError) as error:issues.append(str(error))
        outputs.append({'provider':provider,'ready':not issues,'issues':issues,'normalized_metadata':approved,
            'target':{k:target[k] for k in ('target_id','id','label','generation') if k in target} if target else None})
    return {'ready':all(item['ready'] for item in outputs),'project':pid,'media':media,'normalized_format':normalized,
        'platforms':outputs,'source_sha256':_filehash(source),'scope':'Local media and saved destination checks; no upload or provider request is made.'}


def _verify_target(c,uid,provider,target_id,generation):
    row=c.execute('''SELECT t.generation,t.verified_at,m.generation FROM social_targets t JOIN social_connection_meta m
        ON m.uid=t.uid AND m.provider=t.provider JOIN social_connections s ON s.uid=t.uid AND s.provider=t.provider
        WHERE t.uid=? AND t.provider=? AND t.id=?''',(uid,provider,target_id)).fetchone()
    if not row or row[0]!=generation or row[2]!=generation or row[1]<=int(time.time())-social.TARGET_TTL:
        raise ProviderError('Destination changed or expired. Discover and approve it again.')


def _role(c,uid,actor):
    if not isinstance(actor,str) or not re.fullmatch(r'[0-9a-f]{32}',actor):raise ProviderError('An authenticated publisher must approve this job.')
    row=c.execute('SELECT role FROM workspace_members WHERE workspace=? AND uid=?',(uid,actor)).fetchone()
    if not row or row[0] not in ('owner','admin'):raise ProviderError('Publishing approval no longer has an authorized workspace owner or admin.')


def _approval_hash(pid,provider,raw,settings,actor):return _hash([pid,provider,raw,settings,actor])


def _insert_delivery(c,jid,now):
    c.execute('INSERT INTO publish_delivery VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(job) DO NOTHING',
        (jid,b'','','','','',0,0,'new',0,0,0,now,now,1))


def create(db,root,uid,x,actor=None,idempotency_key=None):
    pid=_id(x.get('project'));_path(root,uid,pid);providers=_providers(x)
    mode=x.get('mode');due=x.get('due',0)
    if mode not in ('draft','now','schedule'):raise ValueError('Choose draft, now or schedule')
    if type(due) is not int or (mode=='schedule' and not int(time.time())<due<=int(time.time())+90*86400):raise ValueError('Choose a future schedule within 90 days')
    raw=x.get('metadata');targets=x.get('targets',{})
    if not isinstance(raw,dict) or not isinstance(targets,dict):raise ValueError('Provide platform metadata')
    metadata={p:_metadata(raw.get(p,{})) for p in providers}
    report=None
    if mode!='draft':
        if x.get('consent') is not True:raise ValueError('Review the destination, audience and metadata, then explicitly approve publishing')
        report=preflight(db,root,uid,{**x,'metadata':metadata})
        if not report['ready']:raise ValueError('; '.join(item['provider']+': '+', '.join(item['issues']) for item in report['platforms'] if item['issues']))
    key=idempotency_key or x.get('request_key')
    if key is not None and (not isinstance(key,str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{8,160}',key)):raise ValueError('Invalid publishing request key')
    payload_hash=_hash({'project':pid,'providers':providers,'metadata':metadata,'mode':mode,'due':due,'targets':targets,'actor':actor if mode!='draft' else None})
    ids=[];now=int(time.time())
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        if key:
            old=c.execute('SELECT payload_hash,jobs FROM publish_requests WHERE uid=? AND request_key=?',(uid,key)).fetchone()
            if old:
                if old[0]!=payload_hash:raise ValueError('This publishing request key belongs to different settings')
                return json.loads(old[1])
        if c.execute("SELECT count(*) FROM publish_jobs WHERE uid=? AND status NOT IN ('published','uploaded_private','cancelled','failed')",(uid,)).fetchone()[0]+len(providers)>200:
            raise ValueError('This workspace has reached the 200 pending/draft publishing job limit')
        if mode!='draft':_role(c,uid,actor)
        for i,p in enumerate(providers):
            jid=uuid.uuid4().hex;ids.append(jid)
            settings={'target_id':targets.get(p),'metadata':metadata[p]}
            approved_by='';approved_at=0;digest=''
            if report:
                item=report['platforms'][i];target=item['target']
                _verify_target(c,uid,p,target['target_id'],target['generation'])
                settings={'target_id':target['target_id'],'generation':target['generation'],'target_label':target['label'],
                    'metadata':item['normalized_metadata'],'source_sha256':report['source_sha256'],'source_size':report['media']['size']}
                approved_by=actor;approved_at=now;digest=_approval_hash(pid,p,metadata[p],settings,actor)
            c.execute('INSERT INTO publish_jobs VALUES(?,?,?,?,?,?,?,?)',(jid,uid,pid,p,_json(metadata[p]),due if mode=='schedule' else now,'draft' if mode=='draft' else 'queued',''))
            c.execute('INSERT INTO publish_options VALUES(?,?,?,?,?)',(jid,_json(settings),approved_by,approved_at,digest))
            _insert_delivery(c,jid,now)
        if key:c.execute('INSERT INTO publish_requests VALUES(?,?,?,?,?)',(uid,key,payload_hash,_json(ids),now))
    return ids


def list_jobs(db,uid):
    with db() as c:
        rows=c.execute('''SELECT j.id,j.project,j.provider,j.metadata,j.due,j.status,j.result,
            o.settings,o.approved_by,o.approved_at,d.remote_id,d.remote_url,d.detail,d.attempts,d.safe_retry
            FROM publish_jobs j LEFT JOIN publish_options o ON o.job=j.id LEFT JOIN publish_delivery d ON d.job=j.id
            WHERE j.uid=? ORDER BY j.due DESC,j.id DESC LIMIT 500''',(uid,)).fetchall()
    result=[]
    for row in rows:
        item=dict(zip(('id','project','provider','metadata','due','status','result'),row[:7]));settings=json.loads(row[7]) if row[7] else {}
        item.update(target_id=settings.get('target_id'),target_label=settings.get('target_label'),approved_by=row[8] or None,
            approved_at=row[9] or None,remote_id=row[10] or None,url=(row[11] or row[6]) if row[5] in ('published','uploaded_private') else '',
            detail=row[12] or (row[6] if not row[6].startswith('https://') else ''),attempts=row[13] or 0,
            safe_retry=bool(row[14]),revision=_hash([row[0],row[3],row[7] or '']))
        result.append(item)
    return result


def edit_draft(db,uid,jid,x):
    _id(jid);raw=_metadata(x.get('metadata',{}));target=x.get('target_id')
    if target is not None:_id(target)
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        row=c.execute('''SELECT j.metadata,o.settings FROM publish_jobs j LEFT JOIN publish_options o ON o.job=j.id
            WHERE j.uid=? AND j.id=? AND j.status='draft' ''',(uid,jid)).fetchone()
        if not row:raise ValueError('Only an available draft can be edited')
        if x.get('revision')!=_hash([jid,row[0],row[1] or '']):raise ValueError('Draft changed. Reload before saving')
        settings={'metadata':raw,'target_id':target}
        c.execute('UPDATE publish_jobs SET metadata=? WHERE uid=? AND id=?',(_json(raw),uid,jid))
        c.execute('INSERT INTO publish_options VALUES(?,?,?,?,?) ON CONFLICT(job) DO UPDATE SET settings=excluded.settings,approved_by=excluded.approved_by,approved_at=0,approval_hash=excluded.approval_hash',
            (jid,_json(settings),'',0,''))
    return {'ok':True}


def action(db,uid,jid,action,root=None,actor=None,options=None):
    _id(jid);options=options or {}
    if action=='cancel':
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            if c.execute("UPDATE publish_jobs SET status='cancelled',result='Cancelled before dispatch' WHERE uid=? AND id=? AND status IN ('draft','queued')",(uid,jid)).rowcount!=1:raise ValueError('Only draft or queued jobs can be cancelled')
        return
    if action not in ('submit','retry'):raise ValueError('Choose submit, retry or cancel')
    with db() as c:
        row=c.execute('''SELECT j.project,j.provider,j.metadata,j.status,o.settings,d.safe_retry
            FROM publish_jobs j LEFT JOIN publish_options o ON o.job=j.id LEFT JOIN publish_delivery d ON d.job=j.id
            WHERE j.uid=? AND j.id=?''',(uid,jid)).fetchone()
    if not row or row[3]!=('draft' if action=='submit' else 'failed') or action=='retry' and not row[5]:raise ValueError('This job cannot be retried safely. Review the remote account first')
    if 'revision' in options and options['revision']!=_hash([jid,row[2],row[4] or '']):
        raise ValueError('Publishing job changed. Reload and review the current revision before approval')
    if root is None or options.get('consent') is not True:raise ValueError('Review and explicitly approve destination, audience and metadata before publishing')
    saved=json.loads(row[4]) if row[4] else {};metadata=_metadata(options.get('metadata',json.loads(row[2])))
    target_id=options.get('target_id',saved.get('target_id'))
    x={'project':row[0],'providers':[row[1]],'metadata':{row[1]:metadata},'targets':{row[1]:target_id}}
    report=preflight(db,root,uid,x)
    if not report['ready']:raise ValueError('; '.join(report['platforms'][0]['issues']))
    item=report['platforms'][0];target=item['target'];now=int(time.time())
    settings={'target_id':target_id,'generation':target['generation'],'target_label':target['label'],
        'metadata':item['normalized_metadata'],'source_sha256':report['source_sha256'],'source_size':report['media']['size']}
    due=options.get('due',now)
    if type(due) is not int or due<now-2 or due>now+90*86400:raise ValueError('Choose now or a future time within 90 days')
    with db() as c:
        c.execute('BEGIN IMMEDIATE');_role(c,uid,actor);_verify_target(c,uid,row[1],target_id,target['generation'])
        current=c.execute('SELECT j.metadata,j.status,o.settings FROM publish_jobs j LEFT JOIN publish_options o ON o.job=j.id WHERE j.uid=? AND j.id=?',(uid,jid)).fetchone()
        if current!=(row[2],row[3],row[4]):raise ValueError('Publishing job changed. Review it again')
        c.execute("UPDATE publish_jobs SET metadata=?,status='queued',due=?,result='' WHERE uid=? AND id=?",(_json(metadata),due,uid,jid))
        c.execute('INSERT INTO publish_options VALUES(?,?,?,?,?) ON CONFLICT(job) DO UPDATE SET settings=excluded.settings,approved_by=excluded.approved_by,approved_at=excluded.approved_at,approval_hash=excluded.approval_hash',
            (jid,_json(settings),actor,now,_approval_hash(row[0],row[1],metadata,settings,actor)))
        _insert_delivery(c,jid,now)
        c.execute("UPDATE publish_delivery SET checkpoint=?,remote_id='',remote_url='',detail='',lease='',lease_until=0,external_write=0,stage='new',poll_errors=0,next_poll=0,updated=?,safe_retry=1 WHERE job=?",(b'',now,jid))


def reschedule(db,uid,ids,due):
    now=int(time.time())
    if not isinstance(ids,list) or not 1<=len(ids)<=100 or len(set(ids))!=len(ids) or type(due) is not int or not now<due<=now+90*86400:raise ValueError('Choose approved queued jobs and a future time within 90 days')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        for jid in ids:
            _id(jid)
            row=c.execute('''SELECT o.approved_at FROM publish_jobs j JOIN publish_options o ON o.job=j.id
                WHERE j.uid=? AND j.id=? AND j.status='queued' ''',(uid,jid)).fetchone()
            if not row or not row[0]:raise ValueError('Only already-approved queued jobs can be rescheduled. Review drafts in Publishing first')
            c.execute('UPDATE publish_jobs SET due=? WHERE uid=? AND id=?',(due,uid,jid))


def access(db,uid,provider):return social.connection(db,uid,provider)[0]
def request(url,token=None,data=None,method=None,headers=None):
    # Compatibility for read-only YouTube analytics. New publishing uses adapters.
    if data is not None or method not in (None,'GET'):raise ProviderError('Use the approved publishing workflow for provider writes.')
    r=Transport('youtube').json('GET',url,token=token,headers=headers)
    return r['headers'],r['data']


def optimize(source,target):
    # Fixed closed GOPs are established by encoding, never inferred from basic
    # stream metadata. Preserve duration and the whole image through padding.
    # Keep landscape sources landscape (16:9 YouTube) and portrait sources 9:16.
    out_w,out_h=1080,1920
    try:
        info=media_info(source)
        if info.get('width',0)>info.get('height',0):
            out_w,out_h=1920,1080
    except Exception:
        pass
    subprocess.run(['ffmpeg','-nostdin','-y','-v','error','-i',str(source),
        '-map','0:v:0','-map','0:a:0?','-vf',
        f'yadif=deint=interlaced,scale={out_w}:{out_h}:force_original_aspect_ratio=decrease:force_divisible_by=2,pad={out_w}:{out_h}:(ow-iw)/2:(oh-ih)/2,setsar=1',
        '-r','30','-fps_mode','cfr','-c:v','libx264','-threads','2','-preset','fast','-crf','23','-pix_fmt','yuv420p',
        '-g','60','-keyint_min','60','-sc_threshold','0','-flags','+cgop','-x264-params','open-gop=0',
        '-c:a','aac','-profile:a','aac_low','-ar','48000','-ac','2','-b:a','192k',
        '-movflags','+faststart',str(target)],
        check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=1200)


def _lease_seconds():
    value=int(os.getenv('PUBLISH_LEASE_SECONDS','90'))
    if not 30<=value<=600:raise ValueError('PUBLISH_LEASE_SECONDS must be 30–600')
    return value


def _claim(db):
    now=time.time();stamp=int(now)
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        c.execute("UPDATE publish_jobs SET status='review',result='Interrupted legacy upload. Check the remote account before creating another job.' WHERE status='uploading' AND id NOT IN (SELECT job FROM publish_delivery)")
        expired=c.execute("SELECT j.id,d.external_write,d.checkpoint FROM publish_jobs j JOIN publish_delivery d ON d.job=j.id WHERE d.lease<>'' AND d.lease_until<=? AND j.status IN ('uploading','processing')",(now,)).fetchall()
        for jid,effect,checkpoint in expired:
            state='review' if effect else 'processing' if checkpoint else 'queued'
            detail='Worker stopped after a possible remote write. Review the remote account; this job was not automatically retried.' if effect else 'Recovering a read-only or undispatched operation.'
            c.execute('UPDATE publish_jobs SET status=?,result=? WHERE id=?',(state,detail,jid))
            c.execute("UPDATE publish_delivery SET lease='',lease_until=0,detail=?,safe_retry=? WHERE job=?",(detail,0 if effect else 1,jid))
        row=c.execute('''SELECT j.id,j.uid,j.project,j.provider,j.metadata,j.status,o.settings,o.approved_by,o.approval_hash,
            d.checkpoint,d.remote_id,d.stage,d.poll_errors,d.created FROM publish_jobs j
            LEFT JOIN publish_options o ON o.job=j.id LEFT JOIN publish_delivery d ON d.job=j.id
            WHERE (j.status='queued' AND j.due<=? OR j.status='processing' AND d.next_poll<=?)
              AND (d.lease IS NULL OR d.lease='') ORDER BY j.due,j.id LIMIT 1''',(stamp,stamp)).fetchone()
        if not row:return None
        jid,uid,pid,provider,metadata,status,settings,actor,digest,checkpoint,remote,stage,errors,created=row
        if not settings or not actor or not digest:
            c.execute("UPDATE publish_jobs SET status='review',result='Legacy or unapproved job. Review destination and settings before creating a new publishing job.' WHERE id=?",(jid,))
            return {'skipped':True}
        parsed=json.loads(settings);raw=json.loads(metadata)
        try:
            if digest!=_approval_hash(pid,provider,raw,parsed,actor):raise ProviderError('Approved content changed. Review this job before publishing.')
            _role(c,uid,actor);_verify_target(c,uid,provider,parsed['target_id'],parsed['generation'])
        except (ProviderError,KeyError) as error:
            detail=str(error) if isinstance(error,ProviderError) else 'Publishing approval is incomplete.'
            c.execute("UPDATE publish_jobs SET status='review',result=? WHERE id=?",(detail,jid))
            c.execute("UPDATE publish_delivery SET detail=?,safe_retry=0,lease='',lease_until=0 WHERE job=?",(detail,jid))
            return {'skipped':True}
        _insert_delivery(c,jid,stamp);lease=secrets.token_hex(24)
        c.execute('UPDATE publish_delivery SET lease=?,lease_until=?,external_write=0,attempts=attempts+1,updated=?,created=? WHERE job=?',(lease,now+_lease_seconds(),stamp,(created or stamp) if checkpoint else stamp,jid))
        c.execute("UPDATE publish_jobs SET status=? WHERE id=?",('processing' if checkpoint else 'uploading',jid))
        return dict(id=jid,uid=uid,project=pid,provider=provider,settings=parsed,checkpoint=bytes(checkpoint or b''),
            remote_id=remote or '',lease=lease,poll_errors=errors or 0,created=(created or stamp) if checkpoint else stamp)


def _renew(db,job):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        return c.execute('UPDATE publish_delivery SET lease_until=? WHERE job=? AND lease=? AND lease_until>?',
            (time.time()+_lease_seconds(),job['id'],job['lease'],time.time())).rowcount==1


def _mark_write(db,job):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        # Operator disablement and destination revocation also fence later effects.
        if os.getenv('ENABLE_LIVE_PUBLISH')!='1':raise ProviderError('Live publishing was disabled before the next remote write.')
        _verify_target(c,job['uid'],job['provider'],job['settings']['target_id'],job['settings']['generation'])
        approved=c.execute('SELECT approved_by FROM publish_options WHERE job=?',(job['id'],)).fetchone()
        _role(c,job['uid'],approved[0] if approved else None)
        if c.execute('UPDATE publish_delivery SET external_write=1,safe_retry=0 WHERE job=? AND lease=? AND lease_until>?',
            (job['id'],job['lease'],time.time())).rowcount!=1:raise ProviderError('Publishing lease was lost before the remote write.')


def _write_occurred(db,job):
    with db() as c:
        r=c.execute('SELECT external_write FROM publish_delivery WHERE job=? AND lease=?',(job['id'],job['lease'])).fetchone()
    return bool(r and r[0])


def _finish(db,job,state,detail,checkpoint=None,remote_id='',url='',safe_retry=False,poll_errors=0,next_poll=0):
    if state not in {'processing','published','uploaded_private','failed','review'}:raise ProviderError('Invalid publishing state')
    encrypted=social.vault().encrypt(_json(checkpoint).encode()) if checkpoint is not None else job['checkpoint']
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        if c.execute('''UPDATE publish_delivery SET checkpoint=?,remote_id=?,remote_url=?,detail=?,lease='',lease_until=0,
            stage=?,poll_errors=?,next_poll=?,updated=?,safe_retry=? WHERE job=? AND lease=? AND lease_until>?''',
            (encrypted,remote_id or job['remote_id'],url,detail[:500],'processing' if encrypted else 'new',poll_errors,next_poll,int(time.time()),int(safe_retry),job['id'],job['lease'],time.time())).rowcount!=1:
            return False
        c.execute('UPDATE publish_jobs SET status=?,result=? WHERE id=? AND uid=?',(state,url if state in ('published','uploaded_private') else detail[:500],job['id'],job['uid']))
    return True


def _safe_url(provider,url):
    if not isinstance(url,str) or len(url)>2048:return False
    try:p=urllib.parse.urlsplit(url)
    except ValueError:return False
    if p.scheme!='https' or p.username or p.password or p.port not in (None,443) or p.fragment:return False
    return p.hostname in {'youtube':{'www.youtube.com'},'facebook':{'www.facebook.com','facebook.com'},'instagram':{'www.instagram.com','instagram.com'},'linkedin':{'www.linkedin.com'}}.get(provider,set())


def run_one(db,root,transport_factory=Transport):
    job=_claim(db)
    if not job:return False
    if job.get('skipped'):return True
    stop=threading.Event()
    def heartbeat():
        while not stop.wait(max(2,_lease_seconds()/3)):
            try:
                if not _renew(db,job):return
            except Exception:return
    thread=threading.Thread(target=heartbeat,daemon=True);thread.start()
    try:
        if os.getenv('ENABLE_LIVE_PUBLISH')!='1':raise ProviderError('Live publishing is disabled by the server operator.')
        settings=job['settings'];provider=job['provider']
        target,token=social.destination(db,job['uid'],provider,settings['target_id'],expected_generation=settings['generation'],credentials=True)
        transport=transport_factory(provider,on_write=lambda:_mark_write(db,job))
        if job['checkpoint']:
            if int(time.time())-job['created']>24*3600:raise ProviderError('Processing verification exceeded 24 hours. Inspect the remote account before creating another upload.')
            try:checkpoint=json.loads(social.vault().decrypt(job['checkpoint']))
            except Exception:raise ProviderError('Saved publishing checkpoint cannot be read. Check the token key.') from None
            result=_invoke(provider,'poll',checkpoint,target,token,transport)
        else:
            source=_path(root,job['uid'],job['project'])
            with tempfile.TemporaryDirectory(prefix='studio-publish-') as folder:
                snapshot=Path(folder)/'approved-source.mp4'
                shutil.copyfile(source,snapshot)
                if snapshot.stat().st_size!=settings['source_size'] or _filehash(snapshot)!=settings['source_sha256']:
                    raise ProviderError('Rendered file changed after approval. Review and approve it again.')
                original=media_info(snapshot)
                path=Path(folder)/'video.mp4'
                # Meta always uses the measured upload profile: matching H.264
                # and AAC names alone says nothing about audio or GOP settings.
                if provider not in ('facebook','instagram') and (original['width'],original['height'],original['fps'],original['video_codec'],original['audio_codec'])==(1080,1920,30.0,'h264','aac'):
                    snapshot.rename(path)
                else:optimize(snapshot,path)
                actual=media_info(path)
                # The final encoded size and duration must satisfy the provider too.
                normalized=_invoke(provider,'preflight',json.loads(_json(settings['metadata'])),target,actual)
                # Adapter preflight output may use normalized keys; preserve the
                # exact approved provider settings, validated initially and again.
                result=_invoke(provider,'start',path,normalized,target,token,transport)
        state=result.get('state');detail=str(result.get('detail') or 'Provider operation completed.')[:500]
        if state=='published':
            url=result.get('url','')
            if not _safe_url(provider,url):raise ProviderError('Provider did not return a usable post review URL.')
            state='uploaded_private' if provider=='youtube' and result.get('visibility')=='private' else 'published'
            _finish(db,job,state,detail,checkpoint=result.get('checkpoint'),remote_id=result.get('remote_id',''),url=url)
        elif state=='processing':
            if not isinstance(result.get('checkpoint'),dict):raise ProviderError('Provider did not return a resumable processing checkpoint.')
            _finish(db,job,'processing',detail,checkpoint=result['checkpoint'],remote_id=result.get('remote_id',''),next_poll=int(time.time())+15)
        elif state in ('failed','review'):
            _finish(db,job,'review',detail,checkpoint=result.get('checkpoint'),remote_id=result.get('remote_id',''))
        else:raise ProviderError('Provider returned an unknown publishing state.')
    except Exception as error:
        effect=_write_occurred(db,job)
        message=str(error)[:500] if isinstance(error,(ProviderError,ProviderTransportError)) else 'Publishing preparation failed. Inspect configuration and the remote account before retrying.'
        if job['checkpoint'] and not effect and isinstance(error,ProviderTransportError) and job['poll_errors']<5:
            count=job['poll_errors']+1
            _finish(db,job,'processing','Status check failed; a read-only retry is scheduled.',poll_errors=count,next_poll=int(time.time())+min(900,15*2**count))
        else:
            uncertain=effect or bool(job['checkpoint'])
            _finish(db,job,'review' if uncertain else 'failed',message,safe_retry=not uncertain)
        LOG.warning('Publishing job stopped (%s)',type(error).__name__)
    finally:
        stop.set();thread.join(timeout=2)
    return True


def worker(db,root):
    count=int(os.getenv('PUBLISH_CONCURRENCY','2'))
    if not 1<=count<=8:raise ValueError('PUBLISH_CONCURRENCY must be 1–8')
    stop=threading.Event();threads=[]
    def loop():
        while not stop.is_set():
            try:found=run_one(db,root)
            except Exception:
                LOG.warning('Publishing worker could not complete a control operation');found=False
            if not found:stop.wait(2)
    for _ in range(count):
        thread=threading.Thread(target=loop,daemon=True);thread.start();threads.append(thread)
    return threads,stop
