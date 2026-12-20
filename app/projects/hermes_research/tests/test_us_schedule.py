import threading
from types import SimpleNamespace as NS

import pytest
from hermes_research.engine import Engine
from hermes_research.us_schedule import MarketSchedule, Deferred, MODEL, ENDPOINT


def bench(url=ENDPOINT):
    connections=[NS(mode="hermes",model=MODEL,base_url=url+"/")]
    return NS(settings=lambda:NS(connections=connections),execution_gate=threading.Lock())


def test_market_only_uses_registered_local_connection_and_shared_gate():
    wb=bench()
    seen=[]
    def generate(prompt,url):
        assert wb.execution_gate.locked()
        seen.append((prompt,url))
        return 1
    schedule=MarketSchedule(wb,None,generate)
    with wb.execution_gate, pytest.raises(Deferred):
        schedule.ask("busy")
    assert schedule.ask("probe")==1 and not wb.execution_gate.locked()
    assert seen==[("probe",ENDPOINT)]
    schedule.workbench=bench("https://example.org")
    with pytest.raises(OSError):
        schedule.ask("do not redirect")
    assert not schedule.workbench.execution_gate.locked()


def test_failure_isolated_and_gate_released():
    def fail(*args):
        raise TimeoutError()
    wb=bench()
    scheduler=MarketSchedule(wb,lambda ask:ask("probe"),fail,clock=lambda:7)
    scheduler.tick()
    assert scheduler.status["state"]=="error" and scheduler.next_poll==37
    assert not wb.execution_gate.locked()


def test_idle_worker_and_delay():
    calls=[]
    def turn(ask):
        calls.append(1)
        return {"state":"busy"}
    clock=[1]
    schedule=MarketSchedule(bench(),turn,clock=lambda:clock[0])
    engine=Engine.__new__(Engine)
    engine.market=schedule
    engine.stop=threading.Event()
    engine.state=NS(has_control_pending=lambda:False,claim=lambda:None)
    engine.wake=NS(wait=lambda _:engine.stop.set(),clear=lambda:None)
    engine.loop()
    assert len(calls)==1
    schedule.tick()
    assert len(calls)==1
    clock[0]+=3
    schedule.tick()
    assert len(calls)==2
    engine.poll_market()
    assert len(calls)==2
