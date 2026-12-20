import socket
from threading import Thread

from hermes_research.storage import FileStore
from hermes_research.us_follow import check_existing, sweep
from hermes_research.us_io import Archive, Transport, receive, send
from hermes_research.us_schedule import Deferred
from test_us_follow import seal, model


def test_standby_busy_resume_and_restore(tmp_path):
    seal(tmp_path)
    store=FileStore(tmp_path/"store")
    active=tmp_path/"active"
    state=tmp_path/"state"
    archive=Archive(store,tmp_path,state,active)
    assert archive.poll(model)==dict(state="standby",waiting=1,verified=0,notes=0)
    assert not state.exists()
    active.touch()
    def busy(prompt):
        raise Deferred()
    assert archive.poll(busy)["state"]=="busy"
    assert not state.exists()
    assert archive.poll(model)["last"]=="HERMES"
    restart=Archive(store,tmp_path,state,active)
    assert restart.poll(busy)["verified"]==1
    active.unlink()
    assert archive.poll(busy)==dict(state="standby",waiting=0,verified=1,notes=1)


def test_one_turn_per_edition_and_retry_fairness(tmp_path):
    import json
    from hermes_research.us_delivery import digest
    e=seal(tmp_path)
    folder=tmp_path/"reports"/e["report"]["session"]
    (folder/"zzz.json").write_text("bad")
    e["report"]["edition"]="latest"
    e["sha256"]=digest(e["report"])
    (folder/"revision-other.json").write_text(json.dumps(e))
    store=FileStore(tmp_path/"store")
    seen,retries={},{}
    for _ in range(3):
        sweep(store,tmp_path,tmp_path/"state",seen,model,limit=1,retries=retries)
    assert len(seen)==2 and len(retries)==1


def test_private_channel_serializes_only_model_requests():
    a,b=socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
    transport=Transport(a.detach())
    def server():
        for _ in range(2):
            assert receive(b)=={"op":"poll"}
            send(b,{"prompt":"sample"})
            send(b,receive(b))
    t=Thread(target=server,daemon=True)
    t.start()
    assert transport(lambda prompt:{"echo":prompt})=={"answer":{"echo":"sample"}}
    def busy(prompt):
        raise Deferred()
    assert transport(busy)=={"busy":True}
    t.join(1)
    assert not t.is_alive()
    b.close()
    transport.channel.close()
