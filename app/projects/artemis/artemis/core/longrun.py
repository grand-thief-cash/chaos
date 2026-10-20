"""Owned long-lived workers: one run identity, bounded callbacks and cooperative stop."""
import json
import math
import threading
import time
from artemis.consts import DeptServices

class QuietCycleLogger:

    def __init__(self, logger):
        self.logger = logger

    def info(self, *a, **kw):
        return self.logger.debug(*a, **kw)

    def __getattr__(self, name):
        return getattr(self.logger, name)

class LongRunSession:

    def __init__(self, owner, request, context_factory, heartbeat_seconds=60, lease_seconds=240):
        self.owner, self.request, self.context_factory = (owner, request, context_factory)
        self.run_id = int(request.task_meta.run_id)
        config = dict(request.task_body.get('longrun') or {})
        self.interval = float(config.get('interval_seconds', 300))
        if not math.isfinite(self.interval) or self.interval <= 0:
            raise ValueError('longrun interval must be positive')
        self.heartbeat_seconds = heartbeat_seconds
        self.lease_seconds = lease_seconds
        self.cancel = threading.Event()
        self.shutdown = threading.Event()
        self.done = threading.Event()
        self.manual_stop = False
        self.suspended = False
        self.lock = threading.Lock()
        self.cycles = 0
        self.last_success = None
        self.last_error = ''
        self.last_stats = {}
        self.last_ack = time.monotonic()
        self.parent = context_factory(request)
        self.client = self.parent.dept_http.get(DeptServices.CRONJOB)
        if not callable(getattr(self.client, 'heartbeat', None)):
            raise ValueError('LONGRUN requires a configured Cronjob client')
        self.thread = threading.Thread(target=self.run, name='longrun-' + str(self.run_id), daemon=False)

    def snapshot(self):
        with self.lock:
            return {'cycles': self.cycles, 'last_success': self.last_success, 'last_error': self.last_error, 'stats': self.last_stats, 'interval_seconds': self.interval}

    def heartbeat(self):
        reply = self.client.heartbeat(self.run_id, self.snapshot(), self.last_error[:1000])
        if reply is None:
            return False
        self.last_ack = time.monotonic()
        if reply.get('stop_requested'):
            self.manual_stop = True
            self.cancel.set()
        return True

    def keepalive(self):
        while not self.cancel.wait(self.heartbeat_seconds):
            if self.shutdown.is_set():
                return
            try:
                ok = self.heartbeat()
            except Exception:
                ok = False
            if not ok and time.monotonic() - self.last_ack >= self.lease_seconds:
                self.suspended = True
                self.cancel.set()
                return

    def run(self):
        heartbeat_thread = None
        try:
            if not self.heartbeat():
                self.suspended = True
                return
            heartbeat_thread = threading.Thread(target=self.keepalive, name='longrun-heartbeat-' + str(self.run_id), daemon=False)
            heartbeat_thread.start()
            body = {k: v for k, v in self.request.task_body.items() if k != 'longrun'}
            cycle_request = self.request.model_copy(update={'task_meta': self.request.task_meta.model_copy(update={'exec_type': 'SYNC'}), 'task_body': body})
            while not self.cancel.is_set():
                ctx = self.context_factory(cycle_request)
                ctx.cancel_event = self.cancel
                if ctx.logger:
                    ctx.logger = QuietCycleLogger(ctx.logger)
                try:
                    ctx.exec_cls().run(ctx)
                    if ctx.has_failed():
                        self.last_error = str(ctx.error or 'collection failed')[:1000]
                    else:
                        self.last_success = time.time()
                        self.last_error = ''
                except Exception as error:
                    if not self.cancel.is_set():
                        self.last_error = str(error)[:1000]
                finally:
                    with self.lock:
                        self.cycles += 1
                        self.last_stats = json.loads(json.dumps(ctx.stats, default=str))
                        if len(json.dumps(self.last_stats)) > 6000:
                            self.last_stats = {'inserted_count': ctx.stats.get('inserted_count'), 'capture_count': ctx.stats.get('capture_count')}
                self.cancel.wait(self.interval)
        except Exception as error:
            self.last_error = str(error)[:1000]
            self.suspended = True
        finally:
            self.cancel.set()
            if heartbeat_thread:
                heartbeat_thread.join(timeout=15)
            if self.manual_stop and (not self.shutdown.is_set()):
                try:
                    self.client.finalize_canceled(self.run_id)
                except Exception:
                    pass
            self.done.set()
            self.owner.finished(self)

    def stop(self):
        self.manual_stop = True
        self.cancel.set()

class LongRunSupervisor:

    def __init__(self, context_factory):
        self.context_factory = context_factory
        self.lock = threading.Lock()
        self.sessions = {}
        self.closing = False

    def start(self, request):
        run_id = int(request.task_meta.run_id)
        with self.lock:
            if self.closing:
                raise ValueError('longrun supervisor is shutting down')
            existing = self.sessions.get(run_id)
            if existing:
                return {'accepted': True, 'existing': True, 'run_id': run_id, 'exec_type': 'LONGRUN'}
            session = LongRunSession(self, request, self.context_factory)
            self.sessions[run_id] = session
            session.thread.start()
        return {'accepted': True, 'existing': False, 'run_id': run_id, 'exec_type': 'LONGRUN'}

    def cancel(self, run_id):
        with self.lock:
            session = self.sessions.get(int(run_id))
        if session:
            session.stop()
            return True
        return False

    def finished(self, session):
        with self.lock:
            if self.sessions.get(session.run_id) is session:
                self.sessions.pop(session.run_id, None)

    def close(self):
        with self.lock:
            self.closing = True
            sessions = list(self.sessions.values())
        for session in sessions:
            session.shutdown.set()
            session.cancel.set()
        for session in sessions:
            session.thread.join(timeout=25)

    def status(self):
        with self.lock:
            sessions = list(self.sessions.values())
        return [{'run_id': s.run_id, 'stop_requested': s.manual_stop, **s.snapshot()} for s in sessions]
