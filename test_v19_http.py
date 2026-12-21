"""HTTP regression for durable credits, tenant boundaries and restart continuity."""
import hashlib
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path


class WorkflowHTTP(unittest.TestCase):
    def test_credits_quota_assets_admin_and_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
            base = 'http://127.0.0.1:' + str(port)
            env = {**os.environ, 'STUDIO_STATE': str(state), 'PUBLIC_ORIGIN': base, 'PORT': str(port),
                   'LOCAL_RENDER_WORKERS': '0', 'PUBLISH_WORKER': '0', 'BILLING_MODE': 'sandbox',
                   'STORAGE_DRIVER': 'local', 'DATABASE_URL': '', 'ADMIN_USER_IDS': '', 'MAIL_MODE':'file', 'MAIL_WORKER':'0', 'REQUIRE_EMAIL_VERIFICATION':'0', 'STUDIO_ENV':'development'}
            proc = None
            cookie = ''
            def call(path, value=None, who=None, headers=None):
                req = urllib.request.Request(base+path, data=None if value is None else json.dumps(value).encode(),
                      headers={'Cookie':cookie if who is None else who, 'Origin':base, 'Content-Type':'application/json', **(headers or {})})
                try: response = urllib.request.urlopen(req, timeout=15)
                except urllib.error.HTTPError as error: response = error
                with response:
                    data = response.read()
                    return response.status, json.loads(data) if data and 'application/json' in response.headers.get('Content-Type', '') else data, response.headers
            def start():
                nonlocal proc
                proc = subprocess.Popen([sys.executable, 'gateway.py'], env=env, cwd=Path(__file__).parent,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                for _ in range(100):
                    try:
                        if call('/readyz')[0] == 200: return
                    except OSError: time.sleep(.05)
                self.fail('Gateway did not start')
            def stop():
                if proc:
                    proc.terminate(); proc.wait(timeout=10)
            try:
                start()
                cookies, users = [], []
                for email in ('one@example.com', 'two@example.com'):
                    status, _, headers = call('/auth/register', {'email':email, 'password':'long-HTTP-password'})
                    self.assertEqual(status,200)
                    cookies.append(headers['Set-Cookie'].split(';')[0])
                    users.append(call('/auth/me',who=cookies[-1])[1]['id'])
                cookie = cookies[0]
                self.assertEqual(call('/api/billing')[1]['available'],30)
                body = {'title':'Persistent job', 'script':'One scene.', 'style':'minimal', 'cost':0, 'credits':-1000}
                status, first, _ = call('/api/projects',body,headers={'Idempotency-Key':'render-once'})
                self.assertEqual(status,201); self.assertEqual(first['credit_cost'],1)
                self.assertEqual(call('/api/projects',body,headers={'Idempotency-Key':'render-once'})[1]['id'],first['id'])
                self.assertEqual(call('/api/projects',dict(body,title='Changed'),headers={'Idempotency-Key':'render-once'})[0],400)
                self.assertEqual(call('/api/projects',body)[0],201)
                self.assertEqual(call('/api/projects',body)[0],400)
                self.assertEqual(call('/api/billing')[1]['reserved'],2)
                self.assertEqual(call('/api/jobs/action',{'id':first['id'],'action':'cancel'},who=cookies[1])[0],400)
                self.assertEqual(call('/api/projects',who=cookies[1])[1],[])
                artifact = state/users[0]/'projects'/first['id']
                artifact.mkdir(parents=True)
                (artifact/'video.mp4').write_bytes(b'uncommitted output')
                self.assertEqual(call('/projects/'+first['id']+'/video.mp4')[0],409)
                self.assertEqual(call('/projects/'+first['id']+'/video.mp4',who=cookies[1])[0],404)
                self.assertEqual(call('/api/publish',{'project':first['id'],'mode':'draft','providers':['youtube'],'metadata':{}})[0],400)
                self.assertEqual(call('/api/admin')[0],403)
                self.assertEqual(call('/api/projects',body,headers={'Origin':'https://other.example'})[0],403)
                self.assertEqual(call('/api/billing/webhook',{})[0],400)
                self.assertEqual(call('/billing.html')[0],200)  # redirect to dashboard
                snapshot = call('/api/billing')[1]
                stop()
                env['ADMIN_USER_IDS'] = users[0]
                start()
                self.assertEqual(call('/api/projects')[1][0]['status'],'queued')
                restored = call('/api/billing')[1]
                self.assertEqual((restored['balance'],restored['reserved'],len(restored['ledger'])),
                                 (snapshot['balance'],snapshot['reserved'],len(snapshot['ledger'])))
                self.assertEqual(call('/api/admin')[0],200)
                self.assertEqual(len(call('/api/admin')[1]['users']),2)
                self.assertEqual(call('/api/admin',who=cookies[1])[0],403)
                for job in call('/api/projects')[1]:
                    self.assertEqual(call('/api/jobs/action',{'id':job['id'],'action':'cancel'})[0],200)
                self.assertEqual(call('/api/billing')[1]['available'],30)
                self.assertEqual(call('/api/billing')[1]['reserved'],0)
                oversized = {'script':'\n'.join('Scene.' for _ in range(20)), 'style':'bold',
                             'storyboard':[{'visual':'cube3d'} for _ in range(20)]}
                self.assertEqual(call('/api/quote',oversized)[1]['credits'],40)
                self.assertEqual(call('/api/projects',oversized)[0],400)
                self.assertEqual(call('/api/billing')[1]['reserved'],0)
                self.assertEqual(call('/api/billing/sandbox',{'plan':'creator'})[0],200)
                once = call('/api/billing')[1]['balance']
                call('/api/billing/sandbox',{'plan':'creator'})
                self.assertEqual(call('/api/billing')[1]['balance'],once)
                self.assertEqual(call('/api/jobs/action',{'id':first['id'],'action':'retry'})[0],202)
                self.assertEqual(call('/api/billing')[1]['reserved'],1)
                with sqlite3.connect(state/'accounts.sqlite') as c:
                    tokens = [r[0] for r in c.execute('SELECT token FROM sessions')]
                raw = cookie.split('=',1)[1]
                self.assertNotIn(raw,tokens)
                self.assertIn(hashlib.sha256(raw.encode()).hexdigest(),tokens)
            finally:
                stop()


if __name__ == '__main__':
    unittest.main()
