"""Development-only crash audit against the Leto database.

Creates a private caller, loopback provider and isolated worker; never claims
ordinary caller jobs. Kills only that worker, then verifies fenced recovery
without replaying the provider call. Removes its own synthetic run afterwards.
"""
from pathlib import Path
import argparse
import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer

import httpx
import yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from leto.config import Config,load
from leto.store import Store


def audit(home):
    current=load(str(home/'config.yaml'))
    if current.environment!='development' or current.schema_name!='leto_dev':
        raise RuntimeError('crash audit is restricted to development')
    values=dict(line.split('=',1) for line in (home/'secrets.env').read_text().splitlines() if line and not line.startswith('#'))
    caller='fault-audit-'+uuid.uuid4().hex[:12]
    requests=[0];accepted=threading.Event()
    class ProviderHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get('Content-Length','0')))
            requests[0]+=1;accepted.set();time.sleep(20)
            body=b'{"model":"synthetic-hold","choices":[{"message":{"content":"{}"}}]}'
            try:
                self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
            except (BrokenPipeError,ConnectionResetError): pass
        def log_message(self,*args): pass
    provider=ThreadingHTTPServer(('127.0.0.1',0),ProviderHandler)
    threading.Thread(target=provider.serve_forever,daemon=True).start()
    import socket
    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1',0));api_port=reservation.getsockname()[1]
    config=Config.model_validate({'schema_name':'leto_dev','host':'127.0.0.1','port':api_port,'workers':1,
      'global_concurrency':2,'interactive_reserve':1,
      'endpoints':{'hold-test':{'provider':'synthetic','model':'synthetic-hold',
        'base_url':f'http://127.0.0.1:{provider.server_port}/v1','identity':'fixed','timeout_seconds':30,
        'credentials':[{'id':caller,'concurrency':1}]}},
      'callers':{caller:{'token_env':'LETO_FAULT_TOKEN','models':['hold-test'],'operation_prefixes':['fault.'],'concurrency':1}}})
    env={**os.environ,'LETO_DATABASE_URL':values[current.database_env],
      'LETO_PAYLOAD_KEY':values[current.encryption_key_env],
      'LETO_ADMIN_TOKEN':secrets.token_urlsafe(32),'LETO_FAULT_TOKEN':secrets.token_urlsafe(32)}
    store=Store(config,dsn=env['LETO_DATABASE_URL'],encryption_key=env['LETO_PAYLOAD_KEY'])
    run_id=None;worker=None
    with tempfile.TemporaryDirectory(prefix='leto-fault-') as temp:
        path=Path(temp)/'config.yaml';path.write_text(yaml.safe_dump(config.model_dump()));path.chmod(0o600)
        log=open(Path(temp)/'worker.log','w')
        def start():
            process=subprocess.Popen([sys.executable,'-m','leto.main','-c',str(path)],
              cwd=Path(__file__).resolve().parents[1],env=env,stdout=log,stderr=log)
            for _ in range(60):
                if process.poll() is not None: raise RuntimeError('isolated audit worker failed to start')
                try:
                    with httpx.Client(timeout=1,trust_env=False) as client:
                        if client.get(f'http://127.0.0.1:{api_port}/health/ready').status_code==200: return process
                except httpx.HTTPError: pass
                time.sleep(.1)
            process.kill();process.wait();raise RuntimeError('isolated audit worker did not become ready')
        try:
            worker=start()
            with httpx.Client(timeout=5,trust_env=False) as client:
                response=client.post(f'http://127.0.0.1:{api_port}/v1/runs',
                  headers={'Authorization':'Bearer '+env['LETO_FAULT_TOKEN'],'Idempotency-Key':str(uuid.uuid4())},
                  json={'delivery':'async','operation':{'name':'fault.crash'},'input':{'type':'text','content':'synthetic'},
                    'instructions':{},'model_preferences':{'preferred':['hold-test']},'deadline_seconds':60,'max_tokens':32})
                response.raise_for_status();run_id=response.json()['run_id']
            if not accepted.wait(10): raise RuntimeError('isolated provider request was not observed')
            worker.kill();worker.wait(timeout=5);worker=None
            with store.transaction() as cursor:
                cursor.execute("UPDATE runs SET heartbeat_at=now()-interval '120 seconds' WHERE id=%s AND caller=%s",(run_id,caller))
            worker=start()  # startup recovery must fail closed, rather than replay.
            result=store.get(run_id,caller)
            assert result['status']=='FAILED' and result['error_code']=='WORKER_LOST_USAGE_UNKNOWN'
            assert len(result['attempts'])==1 and result['usage']['usage_unknown']
            store.finish_run({'id':run_id,'fence':1},result={'stale':True},meta={'actual_model':'stale'})
            final=store.get(run_id,caller)
            assert final['status']=='FAILED' and final['result'] is None
            assert requests[0]==1
            report={'run_id':run_id,'status':final['status'],'error_code':final['error_code'],
              'provider_requests':requests[0],'stale_result_rejected':True,'automatic_replay':False}
            p=home/'worker-recovery-audit.json';p.write_text(json.dumps(report,indent=2));p.chmod(0o600)
            print(json.dumps(report),flush=True)
        finally:
            if worker is not None and worker.poll() is None:
                worker.terminate()
                try: worker.wait(timeout=5)
                except subprocess.TimeoutExpired: worker.kill();worker.wait()
            if run_id:
                with store.transaction() as cursor:
                    cursor.execute('DELETE FROM runs WHERE id=%s AND caller=%s',(run_id,caller))
                    cursor.execute("DELETE FROM endpoint_health WHERE endpoint='hold-test'")
            log.close();store.close();provider.shutdown();provider.server_close()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--home',default=str(Path.home()/'.local/share/leto'))
    audit(Path(parser.parse_args().home).resolve())
