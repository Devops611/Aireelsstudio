"""Independent render worker. Run multiple instances against one database/state.

The render engine runs in a disposable child process. Its process group is killed
on timeout, cancellation, lost lease or shutdown. Every attempt has separate files;
only a currently leased completion is allowed to publish and spend credits.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import render_queue as queue

LOG = logging.getLogger('studio.render_worker')
STYLES = {'cinematic': ('101124', 'A78BFA'), 'minimal': ('F4F4F4', '243447'),
          'neon': ('071A26', '22D3EE'), 'bold': ('171717', 'FACC15')}


def _write_json(path, value):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value), encoding='utf-8')
    tmp.replace(path)


def render_child(spec_path, output_dir):
    # The worker, not an HTTP request, decides these paths.
    from engine import render_video
    from hyperframes_adapter import export_scene_manifest
    from duration_render import DurationFitError, OutputTimingError
    directory = Path(output_dir).resolve()
    project = json.loads(Path(spec_path).read_text(encoding='utf-8'))
    for key in queue.MEASURED_FIELDS:
        project.pop(key, None)
    os.chdir(directory)

    def progress(done, total):
        _write_json(directory/'progress.json', {'progress': min(99, round(done/max(1, total)*100))})

    try:
        render_video(project, directory, STYLES, progress)
    except (DurationFitError, OutputTimingError) as error:
        _write_json(directory/'error.json', error.receipt())
        raise
    export_scene_manifest(project, directory/'scene-manifest.json')
    result = {key: project[key] for key in queue.TIMING_FIELDS}
    result.update({key: project[key] for key in queue.PRESENTATION_FIELDS if key in project})
    result['output_resolution'] = '1080x1920'
    _write_json(directory/'result.json', result)


def _render_failure(directory):
    """Only purpose-built duration errors can become user-facing child failures."""
    from duration_render import failure_message
    try:
        path = directory/'error.json'
        if path.stat().st_size <= 2048:
            message = failure_message(json.loads(path.read_text(encoding='utf-8')))
            if message:
                return message + ' Reserved credits released.'
    except (OSError, ValueError, TypeError):
        pass
    return ('Rendering failed. Check worker logs and installed voice/render dependencies. '
            'Reserved credits released.')


def _check_result_timing(result, target_seconds, pacing_mode='exact', scene_minimums=None):
    """Reject stale/malformed child receipts; the child counted decoded frames."""
    from duration_policy import MAX_SCENES, validate_pacing_mode, validate_target
    from duration_render import OutputTimingError
    try:
        target = validate_target(target_seconds)
        mode = validate_pacing_mode(pacing_mode, target)
        required = ('actual_frames', 'duration', 'container_duration', 'actual_durations',
                    'fps', 'target_seconds', 'narration_seconds', 'timing_mode')
        if not isinstance(result, dict) or any(key not in result for key in required):
            raise ValueError()
        durations = result['actual_durations']
        if not isinstance(durations, list) or not 1 <= len(durations) <= MAX_SCENES:
            raise ValueError()
        project = {'target_seconds': target, 'pacing_mode': mode,
                   'scenes': ['measured scene'] * len(durations), 'storyboard': []}
        if scene_minimums is not None:
            import timeline
            if not isinstance(scene_minimums, (list, tuple)) or len(scene_minimums) != len(durations):
                raise ValueError()
            project['storyboard'] = timeline.validate([{'duration': value} for value in scene_minimums],
                                                      len(durations), target)
        queue._duration_result(project, result)
    except (KeyError, ValueError, TypeError, ArithmeticError):
        raise OutputTimingError() from None


def _stop_process(process):
    if process.poll() is not None:
        return
    try:
        if os.name == 'posix':
            os.killpg(process.pid, signal.SIGTERM)
        else:
            process.terminate()
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        if os.name == 'posix':
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
        process.wait(timeout=5)
    except ProcessLookupError:
        process.wait(timeout=5)


def run_job(db, state_root, job, stop_event=None):
    stop_event = stop_event or threading.Event()
    directory = queue.attempt_directory(state_root, job['uid'], job['id'], job['lease_token'])
    spec_path = directory/'spec.json'
    log_path = directory/'worker.log'
    timeout = int(os.getenv('RENDER_TIMEOUT_SECONDS', '1800'))
    interval = min(5, queue._lease_seconds()/3)
    start = time.monotonic()
    process = None
    try:
        if not 10 <= timeout <= 86400:
            raise ValueError('Render timeout must be between 10 and 86400 seconds')
        directory.mkdir(parents=True, exist_ok=False)
        from studio_media import stage
        stage(state_root, job['uid'], job['spec'], directory)
        _write_json(spec_path, job['spec'])
        child_env = os.environ.copy()
        for var, default in (
            ('OMP_NUM_THREADS', '2'),
            ('OPENBLAS_NUM_THREADS', '2'),
            ('MKL_NUM_THREADS', '2'),
            ('NUMEXPR_NUM_THREADS', '2'),
            ('CT2_INTER_THREADS', '1'),
            ('CT2_INTRA_THREADS', '2'),
        ):
            child_env.setdefault(var, default)
        with log_path.open('wb') as logfile:
            process = subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve()), '--render-job', str(spec_path), str(directory)],
                stdin=subprocess.DEVNULL, stdout=logfile, stderr=logfile,
                env=child_env, start_new_session=(os.name == 'posix'), close_fds=True,
            )
            while True:
                if stop_event.is_set():
                    _stop_process(process)
                    # Leave the lease to expire: a different worker recovers this job.
                    return False
                if time.monotonic()-start > timeout:
                    _stop_process(process)
                    return queue.fail(db, job['id'], job['lease_token'],
                                      'Render exceeded configured time limit; reserved credits released.')
                progress = None
                try:
                    progress = int(json.loads((directory/'progress.json').read_text())['progress'])
                except (OSError, ValueError, KeyError, TypeError):
                    pass
                if not queue.heartbeat(db, job['id'], job['lease_token'], progress):
                    _stop_process(process)
                    LOG.info('Render %s stopped after cancellation or lease loss', job['id'])
                    return False
                if process.poll() is not None:
                    break
                stop_event.wait(interval)
        if process.returncode:
            # The log stays private. Exposing provider errors or filesystem paths
            # via a user API can disclose deployment details.
            LOG.warning('Render %s failed; exit=%s, log=%s', job['id'], process.returncode, log_path)
            return queue.fail(db, job['id'], job['lease_token'], _render_failure(directory))
        result = json.loads((directory/'result.json').read_text(encoding='utf-8'))
        from duration_render import OutputTimingError
        try:
            _check_result_timing(result, job['spec'].get('target_seconds'),
                                 job['spec'].get('pacing_mode', 'exact'),
                                 [scene.get('duration', 0) for scene in
                                  queue._canonical_project(job['spec'])['storyboard']])
        except OutputTimingError as error:
            return queue.fail(db, job['id'], job['lease_token'], str(error) + ' Reserved credits released.')
        result['attempt_dir'] = str(directory)
        accepted = queue.complete(db, job['id'], job['lease_token'], result, state_root=state_root)
        if accepted:
            LOG.info('Rendered %s at 1080x1920', job['id'])
            try:
                import asset_store
                asset_store.sync_project(db, state_root, job['uid'], job['id'])
            except Exception:
                # Completed work remains ready and charged. A failed archive
                # must never trigger another render or a second charge.
                LOG.exception('Archiving failed for completed render %s', job['id'])
            # Preserve accepted deliverables and logs; intermediate scene media
            # and audio can be regenerated from the immutable specification.
            keep = set(queue.ASSETS) | {'worker.log', 'spec.json', 'result.json', 'progress.json'}
            try:
                for artifact in directory.iterdir():
                    if artifact.is_file() and artifact.name not in keep:
                        artifact.unlink(missing_ok=True)
            except OSError:
                LOG.exception('Intermediate cleanup failed for completed render %s', job['id'])
        return accepted
    except Exception:
        LOG.exception('Worker failed while processing %s', job['id'])
        if process is not None:
            _stop_process(process)
        # A database outage must leave the reservation and lease recoverable.
        try:
            queue.fail(db, job['id'], job['lease_token'],
                       'Worker error. Reserved credits released; inspect worker logs before retrying.')
        except Exception:
            LOG.exception('Could not finalize failed render %s; lease recovery will retry', job['id'])
        return False
    finally:
        if process is not None:
            _stop_process(process)


def run_loop(db, state_root, stop_event=None, worker_id=None, once=False):
    stop_event = stop_event or threading.Event()
    worker_id = worker_id or '%s:%s:%s' % (socket.gethostname(), os.getpid(), uuid.uuid4().hex[:8])
    poll = max(.2, min(10, float(os.getenv('RENDER_POLL_SECONDS', '2'))))
    while not stop_event.is_set():
        try:
            queue.worker_ping(db, worker_id)
            job = queue.claim(db, worker_id)
            if job:
                queue.worker_ping(db, worker_id, job['id'])
                run_job(db, state_root, job, stop_event)
                queue.worker_ping(db, worker_id)
            elif not once:
                stop_event.wait(poll)
        except Exception:
            LOG.exception('Worker polling failed; retrying')
            if not once:
                stop_event.wait(poll)
        if once:
            break
    try:
        queue.worker_departed(db, worker_id)
    except Exception:
        LOG.exception('Could not record worker departure')
    return worker_id


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--once', action='store_true', help='Process at most one render and exit')
    parser.add_argument('--worker-id')
    parser.add_argument('--render-job', nargs=2, metavar=('SPEC_PATH', 'OUTPUT_DIR'), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.render_job:
        render_child(*args.render_job)
        return
    logging.basicConfig(level=os.getenv('LOG_LEVEL', 'INFO'), format='%(asctime)s %(levelname)s %(name)s %(message)s')
    import database
    import billing
    db = database.connect
    billing.init(db)
    queue.init(db)
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda signum, frame: stop.set())
    run_loop(db, queue._state_root(), stop_event=stop, worker_id=args.worker_id, once=args.once)


if __name__ == '__main__':
    main()
