"""Real HTTP + two-worker + FFmpeg check. No social/Stripe calls or real charges.

Run from the project root: python scripts/smoke_render.py
Optional --state PATH retains a fresh demo workspace; --output PATH copies the
MP4 and JSON verification receipt. --postgres-url requires an EMPTY disposable DB.
"""
import argparse
import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]


def run(state, output=None, postgres_url=None):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    base = 'http://127.0.0.1:' + str(port)
    env = {**os.environ, 'STUDIO_STATE': str(state), 'PUBLIC_ORIGIN': base,
           'PORT': str(port), 'LOCAL_RENDER_WORKERS': '2', 'PUBLISH_WORKER': '0',
           'STUDIO_ENV': 'development', 'REQUIRE_EMAIL_VERIFICATION': '0', 'MAIL_MODE': 'file', 'MAIL_WORKER': '0',
           'BILLING_MODE': 'sandbox', 'STORAGE_DRIVER': 'local', 'ENABLE_LIVE_PUBLISH': '0',
           'DATABASE_URL': postgres_url or ''}
    if postgres_url:
        import psycopg
        with psycopg.connect(postgres_url) as c:
            tables = c.execute("SELECT tablename FROM pg_tables WHERE schemaname=current_schema()").fetchall()
            if tables:
                raise RuntimeError('Smoke test requires an empty disposable PostgreSQL database')
    cookie = ''
    def request(path, body=None, headers=None, as_user=None):
        req = urllib.request.Request(base+path, data=None if body is None else json.dumps(body).encode(),
                                     headers={'Origin': base, 'Content-Type': 'application/json',
                                              'Cookie': cookie if as_user is None else as_user, **(headers or {})})
        try:
            response = urllib.request.urlopen(req, timeout=30)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            raw = response.read()
            data = json.loads(raw) if raw and 'application/json' in response.headers.get('Content-Type', '') else raw
            return response.status, data, response.headers
    def ok(path, body=None, expected=200, **kw):
        code, value, headers = request(path, body, **kw)
        if code != expected:
            raise AssertionError((path, code, value))
        return value, headers
    state.mkdir(parents=True, exist_ok=True)
    with (state/'smoke.log').open('w') as log:
        proc = subprocess.Popen([sys.executable, str(ROOT/'gateway.py')], env=env, cwd=ROOT,
                                stdout=log, stderr=log)
        try:
            for _ in range(100):
                try:
                    if request('/readyz')[0] == 200:
                        break
                except OSError:
                    time.sleep(.1)
            else:
                raise RuntimeError((state/'smoke.log').read_text()[-4000:])
            assert request('/api/projects', as_user='')[0] == 401
            cookies, ids = [], []
            for name in ('render-demo', 'isolation-check'):
                _, headers = ok('/auth/register', {'email': name+'@example.com', 'password': 'Smoke-test-123456'})
                cookies.append(headers['Set-Cookie'].split(';')[0])
                info, _ = ok('/auth/me', as_user=cookies[-1])
                ids.append(info['id'])
            cookie = cookies[0]
            overview, _ = ok('/api/overview')
            assert overview['billing']['available'] == 30
            assert overview['database'] == ('postgres' if postgres_url else 'sqlite')
            assert request('/api/admin')[0] == 403
            assert request('/api/projects', {}, headers={'Origin': 'https://untrusted.invalid'})[0] == 403
            assert request('/api/billing/webhook', {})[0] == 400
            spec = {'title': 'From idea to impact', 'style': 'cinematic',
                    'script': 'Start with one clear idea.\nCreate a story worth sharing.\nCreate. Render. Connect.',
                    'storyboard': [{'visual': 'orbit'}, {'visual': 'grid'}, {'visual': 'cube3d'}]}
            quote, _ = ok('/api/quote', spec)
            assert quote['credits'] == 4
            first, _ = ok('/api/projects', spec, expected=201, headers={'Idempotency-Key': 'smoke-first'})
            repeat, _ = ok('/api/projects', spec, expected=201, headers={'Idempotency-Key': 'smoke-first'})
            assert repeat['id'] == first['id']
            assert request('/api/projects', dict(spec, title='Different'), headers={'Idempotency-Key': 'smoke-first'})[0] == 400
            second, _ = ok('/api/projects', {'title': 'Parallel production', 'script': 'A second worker brings another idea to life.',
                                             'style': 'neon'}, expected=201,
                           headers={'Idempotency-Key': 'smoke-second'})
            started = time.monotonic()
            concurrent = False
            while time.monotonic() - started < 180:
                items, _ = ok('/api/projects')
                jobs = {p['id']: p for p in items}
                concurrent |= sum(p['status'] == 'rendering' for p in items) >= 2
                if any(jobs[j['id']]['status'] == 'failed' for j in (first, second)):
                    raise AssertionError(jobs)
                if all(jobs[j['id']]['status'] == 'ready' for j in (first, second)):
                    break
                time.sleep(.5)
            else:
                raise RuntimeError('Real render timed out')
            bill, _ = ok('/api/billing')
            assert (bill['available'], bill['reserved'], bill['used']) == (25, 0, 5), bill
            assert sum(e['kind'] == 'capture' for e in bill['ledger']) == 2
            filename = '/projects/'+first['id']+'/video.mp4'
            video, _ = ok(filename)
            assert video and request(filename, as_user=cookies[1])[0] == 404
            part, headers = ok(filename, expected=206, headers={'Range': 'bytes=0-31'})
            assert len(part) == 32 and headers['Content-Range'].startswith('bytes 0-31/')
            assert request(filename, headers={'Range': 'bytes=99999999999-'})[0] == 416
            assert b'-->' in ok('/projects/'+first['id']+'/captions.srt')[0]
            probe = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries',
                'stream=codec_name,codec_type,width,height,r_frame_rate:format=duration', '-of', 'json',
                str(state/ids[0]/'projects'/first['id']/'video.mp4')]))
            video_stream = next(s for s in probe['streams'] if s['codec_type'] == 'video')
            assert (video_stream['codec_name'], video_stream['width'], video_stream['height'], video_stream['r_frame_rate']) == ('h264', 1080, 1920, '30/1')
            assert any(s['codec_name'] == 'aac' for s in probe['streams'])
            # Earlier features now use the same account and metered queue.
            brand, _ = ok('/api/brands', {'name':'Demo Studio', 'client':'Internal demo', 'color':'#A78BFA', 'topic':'Storytelling', 'audience':'Short-form video creators'}, expected=201)
            campaign, _ = ok('/api/campaign', {'name':'Product launch', 'goal':'Awareness', 'topic':'Storytelling',
                            'start':'2026-12-15', 'days':1, 'limit':1, 'providers':['youtube'], 'brand_id':brand['id']}, expected=201)
            ok('/api/campaign/action', {'id':campaign['id'],'action':'dispatch'})
            tasks, _ = ok('/api/agent')
            assert len(tasks) == 1 and tasks[0]['status'] == 'approval'
            draft, _ = ok('/api/publish', {'project':first['id'],'mode':'draft','providers':['youtube'],
                       'metadata':{'youtube':{'title':'Demo','description':'Private workflow test','hashtags':'#Demo'}}}, expected=201)
            assert len(draft['ids']) == 1
            assert ok('/api/publish')[0][0]['status'] == 'draft'
            report = {'version':'2.1.0', 'database':overview['database'], 'rendered_projects':2,
                      'parallel_render_observed':concurrent, 'account_isolation':True,
                      'range_downloads':True, 'idempotent_submission':True, 'used_credits':5,
                      'reserved_after_success':0, 'campaign_approval_flow':True, 'publishing_draft_only':True,
                      'media':probe, 'seconds':round(time.monotonic()-started, 2)}
            if output:
                output.mkdir(parents=True, exist_ok=True)
                (output/'render-verification.json').write_text(json.dumps(report, indent=2))
                shutil.copyfile(state/ids[0]/'projects'/first['id']/'video.mp4', output/'AI-Reels-Studio-v2.1-Demo.mp4')
                shutil.copyfile(state/ids[0]/'projects'/first['id']/'captions.srt', output/'AI-Reels-Studio-v2.1-Demo.srt')
            print(json.dumps(report, indent=2))
            return report
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill(); proc.wait(timeout=5)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state', type=pathlib.Path)
    parser.add_argument('--output', type=pathlib.Path)
    parser.add_argument('--postgres-url')
    args = parser.parse_args()
    if args.state:
        if (args.state/'accounts.sqlite').exists():
            parser.error('--state must be a fresh test directory')
        run(args.state.resolve(), args.output, args.postgres_url)
    else:
        with tempfile.TemporaryDirectory(prefix='reels-smoke-') as tmp:
            run(pathlib.Path(tmp), args.output, args.postgres_url)
