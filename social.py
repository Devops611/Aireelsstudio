"""Official OAuth and server-discovered publishing destinations.

Saved authorization is not a successful upload test. Target IDs can only be
created from provider reads; clients never supply arbitrary publishing authors.
"""
import base64
import hashlib
import json
import os
import re
import secrets
import time
import urllib.parse
import uuid
from cryptography.fernet import Fernet
from provider_common import ProviderError, Transport


def meta_version():
    version=os.getenv('META_API_VERSION','v27.0')
    if not re.fullmatch(r'v\d{1,3}\.0',version):raise ValueError('Set a supported META_API_VERSION such as v27.0.')
    return version

PROVIDERS={
'youtube':('https://accounts.google.com/o/oauth2/v2/auth','https://oauth2.googleapis.com/token','https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly'),
'facebook':('https://www.facebook.com/'+meta_version()+'/dialog/oauth','https://graph.facebook.com/'+meta_version()+'/oauth/access_token','pages_show_list,pages_read_engagement,pages_manage_posts'),
'instagram':('https://www.facebook.com/'+meta_version()+'/dialog/oauth','https://graph.facebook.com/'+meta_version()+'/oauth/access_token','pages_show_list,pages_read_engagement,instagram_basic,instagram_content_publish'),
 'tiktok':('https://www.tiktok.com/v2/auth/authorize/','https://open.tiktokapis.com/v2/oauth/token/','user.info.basic,video.publish'),
 'twitter':('https://twitter.com/i/oauth2/authorize','https://api.twitter.com/2/oauth2/token','tweet.read tweet.write users.read offline.access'),
 'linkedin':('https://www.linkedin.com/oauth/v2/authorization','https://www.linkedin.com/oauth/v2/accessToken','openid profile w_member_social')}
IMPLEMENTED={'youtube','facebook','instagram','linkedin'}
TARGET_TTL=7*86400


def init(db):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        c.executescript('''CREATE TABLE IF NOT EXISTS social_states(state TEXT PRIMARY KEY,uid TEXT,provider TEXT,verifier TEXT,expires INTEGER);
            CREATE TABLE IF NOT EXISTS social_connections(uid TEXT,provider TEXT,token BLOB,created INTEGER,PRIMARY KEY(uid,provider));
            CREATE TABLE IF NOT EXISTS social_connection_meta(
                uid TEXT NOT NULL,provider TEXT NOT NULL,generation TEXT NOT NULL,
                refresh_lease TEXT NOT NULL,refresh_until INTEGER NOT NULL,PRIMARY KEY(uid,provider));
            CREATE TABLE IF NOT EXISTS social_targets(
                id TEXT PRIMARY KEY,uid TEXT NOT NULL,provider TEXT NOT NULL,external_id TEXT NOT NULL,
                label TEXT NOT NULL,details TEXT NOT NULL,secret BLOB NOT NULL,
                generation TEXT NOT NULL,verified_at INTEGER NOT NULL,UNIQUE(uid,provider,external_id));
            CREATE INDEX IF NOT EXISTS social_targets_scope ON social_targets(uid,provider)
        ''')


def config(provider):
    if provider not in PROVIDERS:raise ValueError('Unknown provider')
    prefix=provider.upper()
    return os.getenv(prefix+'_CLIENT_ID'),os.getenv(prefix+'_CLIENT_SECRET')


def vault():return Fernet(os.environ['SOCIAL_TOKEN_KEY'].encode())
def redirect(provider):return os.getenv('PUBLIC_ORIGIN','http://127.0.0.1:8000').rstrip('/')+'/social/callback/'+provider


def _generation(c,uid,provider):
    c.execute('INSERT INTO social_connection_meta VALUES(?,?,?,?,?) ON CONFLICT(uid,provider) DO NOTHING',
              (uid,provider,uuid.uuid4().hex,'',0))
    return c.execute('SELECT generation FROM social_connection_meta WHERE uid=? AND provider=?',(uid,provider)).fetchone()[0]


def _decode(blob):
    try:
        value=json.loads(vault().decrypt(bytes(blob)))
        if not isinstance(value,dict) or not isinstance(value.get('access_token'),str) or not value['access_token']:
            raise ValueError()
        return value
    except Exception:
        raise ProviderError('Saved authorization cannot be read. Check the token key or reconnect this account.') from None


def connection(db,uid,provider,transport=None):
    """Read or refresh token with one refresh lease and a compare-and-swap commit."""
    config(provider)
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        row=c.execute('SELECT token,created FROM social_connections WHERE uid=? AND provider=?',(uid,provider)).fetchone()
        if not row:raise ProviderError('Connect and verify a destination for this platform first.')
        generation=_generation(c,uid,provider)
        token=_decode(row[0]);now=int(time.time())
        try:
            raw_ttl=token.get('expires_in')
            if isinstance(raw_ttl,bool):raise ValueError()
            ttl=None if raw_ttl is None else int(raw_ttl)
            if ttl is not None and not 0<=ttl<=315360000:raise ValueError()
        except (ValueError,TypeError,OverflowError):raise ProviderError('Provider token expiry is invalid; reconnect the account.')
        if ttl is None or row[1]+ttl>now+90:return token['access_token'],generation
        if provider not in ('youtube','tiktok','twitter','linkedin') or not token.get('refresh_token'):
            raise ProviderError('Authorization expired. Reconnect and rediscover this destination.')
        client,secret=config(provider)
        if not client or not secret:raise ProviderError('Provider application credentials are missing.')
        lease=uuid.uuid4().hex
        changed=c.execute('''UPDATE social_connection_meta SET refresh_lease=?,refresh_until=?
            WHERE uid=? AND provider=? AND generation=? AND refresh_until<=?''',
            (lease,now+90,uid,provider,generation,now)).rowcount
        if changed!=1:raise ProviderError('Authorization is refreshing. Try again shortly.')
    transport=transport or Transport(provider)
    form={'grant_type':'refresh_token','refresh_token':token['refresh_token'],
          'client_key' if provider=='tiktok' else 'client_id':client,'client_secret':secret}
    headers={}
    if provider=='twitter':
        form.pop('client_secret');headers['Authorization']='Basic '+base64.b64encode((client+':'+secret).encode()).decode()
    try:
        transport.mark_write()
        reply=transport.json('POST',PROVIDERS[provider][1],form=form,headers=headers)['data']
        if not isinstance(reply,dict) or not isinstance(reply.get('access_token'),str) or not reply['access_token']:
            raise ProviderError('Token refresh was not confirmed. Reconnect this account.')
        merged={**token,**reply}
        # Provider may rotate the refresh token. A missing replacement preserves it.
        if not reply.get('refresh_token'):merged['refresh_token']=token['refresh_token']
        encrypted=vault().encrypt(json.dumps(merged).encode())
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            current=c.execute('SELECT generation,refresh_lease,refresh_until FROM social_connection_meta WHERE uid=? AND provider=?',(uid,provider)).fetchone()
            if current!=(generation,lease,now+90) or int(time.time())>=now+90:
                raise ProviderError('Connection changed during token refresh; reconnect before publishing.')
            if c.execute('UPDATE social_connections SET token=?,created=? WHERE uid=? AND provider=? AND token=?',
                         (encrypted,int(time.time()),uid,provider,row[0])).rowcount!=1:
                raise ProviderError('Connection changed during token refresh; reconnect before publishing.')
            c.execute('UPDATE social_connection_meta SET refresh_lease=?,refresh_until=0 WHERE uid=? AND provider=? AND refresh_lease=?',('',uid,provider,lease))
        return merged['access_token'],generation
    except Exception:
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            c.execute('UPDATE social_connection_meta SET refresh_lease=?,refresh_until=0 WHERE uid=? AND provider=? AND refresh_lease=?',('',uid,provider,lease))
        raise


def status(db,uid):
    with db() as c:
        connected={r[0] for r in c.execute('SELECT provider FROM social_connections WHERE uid=?',(uid,))}
        counts={r[0]:(r[1],r[2]) for r in c.execute('SELECT provider,count(*),max(verified_at) FROM social_targets WHERE uid=? GROUP BY provider',(uid,))}
    return [{'provider':p,'configured':bool(all(config(p)) and os.getenv('SOCIAL_TOKEN_KEY')),
        'authorized':p in connected,'adapter_available':p in IMPLEMENTED,
        'targets_count':counts.get(p,(0,0))[0],'last_discovered':counts.get(p,(0,0))[1] or None,
        'connection_state':'authorized' if p in connected else 'not_connected',
        'live_publishing_enabled':os.getenv('ENABLE_LIVE_PUBLISH')=='1',
        'note':('Instagram publishing uses Facebook Login and a connected professional account.' if p=='instagram' else
                'Upload adapter is pending; connection and draft preparation remain available.' if p not in IMPLEMENTED else
                'Discover destinations to verify account access. A saved authorization is not a publishing test.')}
        for p in PROVIDERS]


def start(db,uid,provider):
    client,secret=config(provider);vault()
    if not client or not secret:raise ValueError('Provider not configured')
    login_config=os.getenv(provider.upper()+'_LOGIN_CONFIG_ID','') if provider in ('facebook','instagram') else ''
    if login_config and not re.fullmatch(r'[0-9]{1,40}',login_config):
        raise ValueError('Set a numeric Facebook Login for Business configuration ID.')
    state=secrets.token_urlsafe(32);verifier=secrets.token_urlsafe(48)
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        c.execute('DELETE FROM social_states WHERE expires<?',(int(time.time()),))
        c.execute('INSERT INTO social_states VALUES(?,?,?,?,?)',(state,uid,provider,verifier,int(time.time())+600))
    url,_,scope=PROVIDERS[provider]
    q={'client_key' if provider=='tiktok' else 'client_id':client,'redirect_uri':redirect(provider),'response_type':'code','scope':scope,'state':state}
    if provider=='twitter':q.update(code_challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('='),code_challenge_method='S256')
    if provider=='youtube':q.update(access_type='offline',prompt='consent')
    if login_config:
        q.pop('scope',None);q['config_id']=login_config
    return url+'?'+urllib.parse.urlencode(q)


def callback(db,uid,provider,query):
    config(provider)
    state=query.get('state',[''])[0];code=query.get('code',[''])[0]
    if not isinstance(code,str) or len(code)>8192 or not code:raise ValueError('Invalid OAuth callback')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        row=c.execute('SELECT verifier FROM social_states WHERE state=? AND uid=? AND provider=? AND expires>?',(state,uid,provider,int(time.time()))).fetchone()
        if not row or row[0].startswith('claimed:'):raise ValueError('Invalid OAuth callback')
        claimed='claimed:'+uuid.uuid4().hex
        if c.execute('UPDATE social_states SET verifier=? WHERE state=? AND verifier=?',(claimed,state,row[0])).rowcount!=1:raise ValueError('State already used')
    client,secret=config(provider)
    form={'grant_type':'authorization_code','code':code,'redirect_uri':redirect(provider),
          'client_key' if provider=='tiktok' else 'client_id':client,'client_secret':secret};headers={}
    if provider=='twitter':
        form['code_verifier']=row[0];form.pop('client_secret');headers['Authorization']='Basic '+base64.b64encode((client+':'+secret).encode()).decode()
    transport=Transport(provider);transport.mark_write()
    token=transport.json('POST',PROVIDERS[provider][1],form=form,headers=headers)['data']
    if not isinstance(token,dict) or not token.get('access_token'):raise ProviderError('Authorization did not return an access token.')
    encrypted=vault().encrypt(json.dumps(token).encode())
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        if not c.execute('SELECT 1 FROM social_states WHERE state=? AND uid=? AND provider=? AND verifier=? AND expires>?',(state,uid,provider,claimed,int(time.time()))).fetchone():
            raise ProviderError('Authorization was cancelled or expired. Reconnect explicitly to continue.')
        c.execute('DELETE FROM social_states WHERE state=? AND verifier=?',(state,claimed))
        c.execute('INSERT INTO social_connections VALUES(?,?,?,?) ON CONFLICT(uid,provider) DO UPDATE SET token=excluded.token,created=excluded.created',
                  (uid,provider,encrypted,int(time.time())))
        c.execute('INSERT INTO social_connection_meta VALUES(?,?,?,?,?) ON CONFLICT(uid,provider) DO UPDATE SET generation=excluded.generation,refresh_lease=excluded.refresh_lease,refresh_until=0',
                  (uid,provider,uuid.uuid4().hex,'',0))
        c.execute('DELETE FROM social_targets WHERE uid=? AND provider=?',(uid,provider))


def disconnect(db,uid,provider):
    config(provider)
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        c.execute('DELETE FROM social_connections WHERE uid=? AND provider=?',(uid,provider))
        c.execute('DELETE FROM social_targets WHERE uid=? AND provider=?',(uid,provider))
        c.execute('DELETE FROM social_connection_meta WHERE uid=? AND provider=?',(uid,provider))
        c.execute('DELETE FROM social_states WHERE uid=? AND provider=?',(uid,provider))


def targets(db,uid,provider=None):
    if provider is not None:config(provider)
    with db() as c:
        rows=c.execute('''SELECT t.id,t.provider,t.external_id,t.label,t.details,t.verified_at,
            CASE WHEN m.generation=t.generation THEN 1 ELSE 0 END FROM social_targets t
            LEFT JOIN social_connection_meta m ON m.uid=t.uid AND m.provider=t.provider
            WHERE t.uid=?'''+(' AND t.provider=?' if provider else '')+' ORDER BY t.provider,t.label',
            (uid,provider) if provider else (uid,)).fetchall()
    return [dict(id=r[0],provider=r[1],external_id=r[2],label=r[3],kind=json.loads(r[4]).get('kind'),
        verified_at=r[5],current=bool(r[6] and r[5]>int(time.time())-TARGET_TTL),verification_scope='provider destination read; publishing untested') for r in rows]


def discover(db,uid,provider,transport=None):
    if provider not in IMPLEMENTED:raise ProviderError('Destination discovery for this platform is not implemented in this release.')
    access,generation=connection(db,uid,provider)
    transport=transport or Transport(provider);found=[]
    if provider=='youtube':
        data=transport.json('GET','https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true&maxResults=50',token=access)['data']
        for item in data.get('items',[]):
            external=item.get('id','')
            if re.fullmatch(r'UC[A-Za-z0-9_-]{22}',external):
                found.append((external,str(item.get('snippet',{}).get('title') or 'YouTube channel')[:160],{'id':external,'kind':'channel'},''))
    elif provider=='linkedin':
        data=transport.json('GET','https://api.linkedin.com/v2/userinfo',token=access)['data']
        subject=data.get('sub','')
        if isinstance(subject,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,128}',subject):
            found.append((subject,str(data.get('name') or 'LinkedIn member')[:160],{'id':subject,'kind':'person','author':'urn:li:person:'+subject},''))
    else:
        after=None
        for page in range(5):
            params={'fields':'id,name,access_token,tasks,instagram_business_account{id,username}','limit':'100'}
            if after:params['after']=after
            data=transport.json('GET','https://graph.facebook.com/'+meta_version()+'/me/accounts?'+urllib.parse.urlencode(params),token=access)['data']
            for item in data.get('data',[]):
                page_id=item.get('id','');page_token=item.get('access_token');tasks=item.get('tasks',[])
                if not isinstance(page_id,str) or not page_id.isdigit() or not isinstance(page_token,str) or not page_token:continue
                if not isinstance(tasks,list) or not set(tasks).intersection({'MANAGE','CREATE_CONTENT','PROFILE_PLUS_MANAGE','PROFILE_PLUS_CREATE_CONTENT'}):continue
                if provider=='facebook':
                    found.append((page_id,str(item.get('name') or 'Facebook Page')[:160],{'id':page_id,'kind':'page'},page_token))
                else:
                    ig=item.get('instagram_business_account') or {};ig_id=ig.get('id','')
                    if isinstance(ig_id,str) and ig_id.isdigit():
                        found.append((ig_id,str(ig.get('username') or item.get('name') or 'Instagram professional account')[:160],
                            {'id':ig_id,'kind':'instagram','page_id':page_id,'login':'facebook'},page_token))
            paging=data.get('paging') or {}
            if not paging.get('next'):break
            after=(paging.get('cursors') or {}).get('after')
            if not isinstance(after,str) or not 1<=len(after)<=2000:raise ProviderError('Provider pagination was invalid.')
        else:raise ProviderError('More than 500 destinations were returned. Narrow the app permissions and reconnect.')
    if not found:
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            c.execute('DELETE FROM social_targets WHERE uid=? AND provider=? AND generation=?',(uid,provider,generation))
        raise ProviderError('No eligible destination was returned. Check account type, app permissions and granted scopes.')
    if len({r[0] for r in found})!=len(found):raise ProviderError('Provider returned duplicate destinations.')
    now=int(time.time())
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        current=c.execute('SELECT generation FROM social_connection_meta WHERE uid=? AND provider=?',(uid,provider)).fetchone()
        if current!=(generation,) or not c.execute('SELECT 1 FROM social_connections WHERE uid=? AND provider=?',(uid,provider)).fetchone():
            raise ProviderError('Connection changed. Discover destinations again.')
        previous={r[0]:r[1] for r in c.execute('SELECT external_id,id FROM social_targets WHERE uid=? AND provider=?',(uid,provider))}
        c.execute('DELETE FROM social_targets WHERE uid=? AND provider=?',(uid,provider))
        for external,label,details,page_token in found:
            secret=vault().encrypt(json.dumps({'access_token':page_token}).encode()) if page_token else b''
            c.execute('INSERT INTO social_targets VALUES(?,?,?,?,?,?,?,?,?)',
                (previous.get(external,uuid.uuid4().hex),uid,provider,external,label,json.dumps(details),secret,generation,now))
    return targets(db,uid,provider)


def destination(db,uid,provider,target_id,*,expected_generation=None,credentials=False):
    if not isinstance(target_id,str) or not re.fullmatch(r'[0-9a-f]{32}',target_id):raise ProviderError('Choose a discovered destination.')
    with db() as c:
        row=c.execute('''SELECT t.external_id,t.label,t.details,t.secret,t.generation,t.verified_at,m.generation
            FROM social_targets t JOIN social_connection_meta m ON m.uid=t.uid AND m.provider=t.provider
            JOIN social_connections s ON s.uid=t.uid AND s.provider=t.provider WHERE t.uid=? AND t.provider=? AND t.id=?''',
            (uid,provider,target_id)).fetchone()
    if not row or row[4]!=row[6] or (expected_generation and row[4]!=expected_generation):raise ProviderError('Destination authorization changed. Rediscover and approve the destination again.')
    if row[5]<=int(time.time())-TARGET_TTL:raise ProviderError('Destination verification expired. Discover accounts again before publishing.')
    target=json.loads(row[2]);target.update(target_id=target_id,label=row[1],generation=row[4])
    if not credentials:return target
    token,generation=connection(db,uid,provider)
    if generation!=row[4]:raise ProviderError('Destination authorization changed. Approve it again.')
    if row[3]:
        try:token=json.loads(vault().decrypt(bytes(row[3])))['access_token']
        except Exception:raise ProviderError('Page credentials cannot be read. Rediscover this destination.') from None
    return target,token
