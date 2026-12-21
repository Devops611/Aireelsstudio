import unittest, tempfile, subprocess, os, sys, socket, time, json, urllib.request, urllib.error
from pathlib import Path
class Release(unittest.TestCase):
 def test_http(self):
  with tempfile.TemporaryDirectory() as d:
   with socket.socket() as s: s.bind(('127.0.0.1',0)); port=s.getsockname()[1]
   base=f'http://127.0.0.1:{port}'
   p=subprocess.Popen([sys.executable,'gateway.py'],env={**os.environ,'STUDIO_STATE':d,'PORT':str(port),'PUBLIC_ORIGIN':base,'DATABASE_URL':'','BILLING_MODE':'sandbox','LOCAL_RENDER_WORKERS':'0','PUBLISH_WORKER':'0','MAIL_MODE':'file','MAIL_WORKER':'0','REQUIRE_EMAIL_VERIFICATION':'0','STUDIO_ENV':'development'},start_new_session=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
   def req(path,data=None,cookie='',origin=base):
    r=urllib.request.Request(base+path,data=None if data is None else json.dumps(data).encode(),headers={'Origin':origin,'Cookie':cookie,'Content-Type':'application/json'})
    try: response=urllib.request.urlopen(r,timeout=30)
    except urllib.error.HTTPError as e: response=e
    with response: return response.status,response.read(),response.headers
   try:
    for _ in range(100):
     try:
      if req('/healthz')[0]==200: break
     except OSError: time.sleep(.1)
    self.assertEqual(req('/api/projects')[0],401)
    cookies=[]; ids=[]
    for name in ('alice','bob'):
     status,_,h=req('/auth/register',{'email':name+'@example.com','password':'long-password-123'}); self.assertEqual(status,200); cookies.append(h['Set-Cookie'].split(';')[0]); ids.append(json.loads(req('/auth/me',cookie=cookies[-1])[1])['id'])
    self.assertEqual(req('/api/projects',cookie=cookies[0])[0],200)
    pid='a'*32; folder=Path(d)/ids[0]/'projects'/pid; folder.mkdir(parents=True); (folder/'captions.srt').write_text('private')
    self.assertEqual(req(f'/projects/{pid}/captions.srt',cookie=cookies[0])[1],b'private')
    self.assertEqual(req(f'/projects/{pid}/captions.srt',cookie=cookies[1])[0],404)
    self.assertEqual(req('/api/projects',{},cookies[0],origin='https://other.example')[0],403)
    self.assertEqual(req('/auth/logout',{},cookies[0])[0],200); self.assertEqual(req('/auth/me',cookie=cookies[0])[0],401)
    for _ in range(6): self.assertEqual(req('/auth/login',{'email':'bad@example.com','password':'wrong'})[0],400)
    self.assertEqual(req('/auth/login',{'email':'bad@example.com','password':'wrong'})[0],429)
   finally:
    import signal
    os.killpg(p.pid,signal.SIGTERM); p.wait(timeout=10)
if __name__=='__main__': unittest.main()
