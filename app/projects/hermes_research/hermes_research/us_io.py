"""Private storage adapter for root-owned producer files. No timer, listener or model access."""
import json
import logging
import os
from pathlib import Path
import socket
import sys

from .us_follow import check_existing, sweep
from .us_schedule import Deferred
from .us_delivery import BUCKET, PREFIX
from .storage import ObjectStore


def send(channel, data):
    packet=json.dumps(data,allow_nan=False).encode()
    if len(packet)>60000 or channel.send(packet)!=len(packet):
        raise OSError("Market message exceeds limit")


def receive(channel):
    raw=channel.recv(65536)
    if not raw:
        raise EOFError()
    return json.loads(raw)


class Transport:
    def __init__(self, fd):
        self.channel=socket.socket(fileno=fd)
        self.channel.set_inheritable(False)
        self.channel.settimeout(90)

    def __call__(self, ask):
        send(self.channel,{"op":"poll"})
        while True:
            msg=receive(self.channel)
            if "prompt" not in msg:
                return msg
            try:
                reply={"answer":ask(msg["prompt"])}
            except Deferred:
                reply={"busy":True}
            except Exception:
                reply={"unavailable":True}
            send(self.channel,reply)


def open_store():
    from urllib3 import PoolManager, Retry, Timeout
    cfg=Path("/run/us-store.json")
    if cfg.stat().st_mode & 0o077:
        raise ValueError("Private store configuration required")
    config=json.loads(cfg.read_text())
    if config["bucket"]!=BUCKET:
        raise ValueError("Dedicated US bucket required")
    http=PoolManager(timeout=Timeout(connect=3,read=8), retries=Retry(total=1,backoff_factor=0.2))
    return ObjectStore(config,prefix=PREFIX,http_client=http)


class Archive:
    def __init__(self,store,root,state,active):
        self.store,self.root,self.state,self.active=store,root,state,active
        self.seen,self.retries={},{}
        self.last=None

    def poll(self,ask):
        if not self.active.is_file():
            self.seen.clear()
            return dict(state="standby",**check_existing(self.store,self.root,self.state))
        counts=sweep(self.store,self.root,self.state,self.seen,ask,limit=1,retries=self.retries)
        for key in counts:
            if key in ("HERMES","UNAVAILABLE","CONFLICT","INSUFFICIENT","TEMPLATE"):
                self.last=key
        status=("busy" if "BUSY" in counts else "pending" if "PENDING" in counts
                else "retry" if "RETRY" in counts else "degraded" if self.last in ("CONFLICT","UNAVAILABLE")
                else "ready")
        return dict(state=status,verified=len(self.seen),last=self.last,failed=len(self.retries))


def serve(channel):
    def infer(prompt):
        send(channel,{"prompt":prompt})
        reply=receive(channel)
        if reply.get("busy"):
            raise Deferred()
        if "answer" not in reply:
            raise OSError("Model unavailable")
        return reply["answer"]

    archive=None
    while True:
        try:
            request=receive(channel)
        except EOFError:
            return
        if request!={"op":"poll"}:
            return
        try:
            if archive is None:
                archive=Archive(open_store(),Path("/input"),Path("/state"),Path("/run/us-control/active"))
            result=archive.poll(infer)
        except Exception as exc:
            logging.warning("Market storage check failed (%s)",type(exc).__name__)
            result={"state":"error"}
        send(channel,result)


def bootstrap():
    # Only this adapter reads producer-owned 0600 files. Drop SETUID before any I/O.
    import ctypes
    if os.getuid()!=0 or os.getgid()!=1000 or 0 in os.getgroups():
        raise RuntimeError("Expected bootstrap identity 0:1000")
    client,storage=socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
    if not os.fork():
        client.close()
        os.environ.clear()
        header=(ctypes.c_uint32*2)(0x20080522,0)
        empty=(ctypes.c_uint32*6)()
        if ctypes.CDLL(None).capset(header,empty)!=0:
            os._exit(1)
        serve(storage)
        os._exit(0)
    storage.close()
    os.setuid(1000)
    if os.getresuid()!=(1000,1000,1000):
        raise RuntimeError("Failed to drop bootstrap identity")
    client.set_inheritable(True)
    os.environ["HERMES_US_FD"]=str(client.fileno())
    os.execv(sys.executable,[sys.executable,"-m","uvicorn",*sys.argv[1:]])


if __name__=="__main__":
    bootstrap()
