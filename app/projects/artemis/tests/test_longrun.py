import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from artemis.consts import DeptServices
from artemis.core.longrun import LongRunSupervisor, LongRunSession
from artemis.models.task_req import TaskRunReq


def wait_for(predicate, timeout=2):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    assert predicate()


class Client:
    available = True
    stop = False
    def __init__(self):
        self.finalized = []
        self.heartbeats = []
    def heartbeat(self, run_id, snapshot, message):
        self.heartbeats.append((run_id, snapshot))
        return {'stop_requested': self.stop} if self.available else None
    def finalize_canceled(self, run_id):
        self.finalized.append(run_id)


def fixture():
    client = Client()
    calls = []
    class Unit:
        def run(self, ctx):
            calls.append(ctx)
            ctx.stats['inserted_count'] = 1
    def context(request):
        return SimpleNamespace(dept_http={DeptServices.CRONJOB: client}, exec_cls=Unit,
            logger=None, stats={}, has_failed=lambda: False)
    req = TaskRunReq.model_validate({'meta': {'run_id': 71, 'task_id': 8,
        'exec_type': 'LONGRUN'}, 'body': {'scope': 'quotes', 'longrun': {'interval_seconds': .02}}})
    return client, calls, context, req


def test_duplicate_dispatch_and_cycles_share_one_identity_until_stop():
    client, calls, factory, req = fixture()
    owner = LongRunSupervisor(factory)
    try:
        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(lambda _: owner.start(req), range(20)))
        assert sum(not x['existing'] for x in results) == 1
        wait_for(lambda: len(calls) >= 3)
        assert len(owner.status()) == 1
        assert not client.finalized
        assert owner.cancel(71)
        wait_for(lambda: not owner.status())
        count = len(calls)
        time.sleep(.05)
        assert len(calls) == count and client.finalized == [71]
        assert all(x[0] == 71 for x in client.heartbeats)
    finally:
        owner.close()


def test_shutdown_suspends_identity_without_terminal_callback():
    client, calls, factory, req = fixture()
    owner = LongRunSupervisor(factory)
    owner.start(req)
    wait_for(lambda: len(calls) >= 1)
    owner.close()
    assert not owner.status() and not client.finalized
    # A new process can accept the SAME persisted run after lease expiry.
    replacement = LongRunSupervisor(factory)
    replacement.start(req)
    wait_for(lambda: len(calls) >= 2)
    replacement.close()
    assert not client.finalized


def test_no_work_before_coordinator_ack_and_stop_ack_prevents_fetch():
    for stop, available in [(False, False), (True, True)]:
        client, calls, factory, req = fixture()
        client.stop, client.available = stop, available
        owner = LongRunSupervisor(factory)
        owner.start(req)
        wait_for(lambda: not owner.status())
        assert not calls
        assert client.finalized == ([71] if stop else [])
        owner.close()


def test_lost_coordinator_lease_stops_business_work():
    client, calls, factory, req = fixture()
    owner = LongRunSupervisor(factory)
    session = LongRunSession(owner, req, factory, heartbeat_seconds=.01, lease_seconds=.04)
    owner.sessions[71] = session
    session.thread.start()
    wait_for(lambda: len(calls) >= 1)
    client.available = False
    assert session.done.wait(1)
    count = len(calls)
    time.sleep(.06)
    assert session.suspended and len(calls) == count and not client.finalized
    owner.close()
