#!/usr/bin/env python3
"""Deploy Leto on a Linux host from a checkout; no other service is stopped.

Requires Python 3.11+, an existing private config/env, and a migrated Leto DB.
Uses immutable release directories, a user systemd service, health checks and rollback.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
from pathlib import Path
import shutil
import subprocess
import time
import urllib.request

ROOT=Path(__file__).resolve().parents[2]
PROJECT=ROOT/'app/projects/leto'


def run(*args,**kwargs):
    subprocess.run(args,check=True,**kwargs)


def file_hash(path): return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--home',default=str(Path.home()/'.local/share/leto'))
    parser.add_argument('--python',default='python3')
    parser.add_argument('--port',default=8088,type=int)
    parser.add_argument('--migrate',action='store_true')
    parser.add_argument('--rollback',action='store_true')
    parser.add_argument('--wheelhouse',help='optional preverified wheel directory for offline deployment')
    parser.add_argument('--service-name',default='leto',help='Leto-prefixed unit name; isolated audits use a separate unit')
    args=parser.parse_args()
    if os.name!='posix': raise RuntimeError('run this script on the Linux deployment host')
    if not re.fullmatch(r'leto(?:-[a-z0-9-]+)?',args.service_name): raise RuntimeError('unit name must be Leto-prefixed')
    unit_name=args.service_name+'.service'
    home=Path(args.home).resolve()
    config=home/'config.yaml'; env=home/'secrets.env'
    if not config.exists() or not env.exists(): raise RuntimeError('provision private config.yaml and secrets.env first')
    if env.stat().st_mode & 0o077: raise RuntimeError('secrets.env must have mode 0600')
    current=home/'current'; previous=home/'previous'
    unit_dir=Path.home()/'.config/systemd/user'
    if args.rollback:
        if not previous.is_symlink(): raise RuntimeError('no previous release')
        target=previous.resolve()
        if not (target/unit_name).exists(): raise RuntimeError('previous release lacks its service definition')
        old=current.resolve() if current.is_symlink() else None
        swap_link(current,target)
        shutil.copy2(target/unit_name,unit_dir/unit_name)
        run('systemctl','--user','daemon-reload')
        run('systemctl','--user','restart',unit_name)
        health(args.port)
        if old: swap_link(previous,old)
        print('Leto rollback healthy'); return
    fingerprint=hashlib.sha256()
    for folder in ['leto','migrations','web']:
        for path in sorted((PROJECT/folder).rglob('*')):
            if path.is_file() and '__pycache__' not in path.parts:
                fingerprint.update(path.relative_to(PROJECT).as_posix().encode()); fingerprint.update(path.read_bytes())
    fingerprint.update((PROJECT/'requirements.txt').read_bytes())
    fingerprint.update((PROJECT/'requirements.lock').read_bytes())
    release=home/'releases'/fingerprint.hexdigest()[:16]
    release.mkdir(parents=True,exist_ok=True)
    for folder in ['leto','migrations','web']:
        shutil.copytree(PROJECT/folder,release/folder,dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copy2(PROJECT/'requirements.txt',release/'requirements.txt')
    shutil.copy2(PROJECT/'requirements.lock',release/'requirements.lock')
    shutil.copy2(PROJECT/'pytest.ini',release/'pytest.ini')
    venv=home/'venvs'/file_hash(PROJECT/'requirements.lock')[:12]
    if not (venv/'bin/python').exists(): run(args.python,'-m','venv',str(venv))
    wheels=Path(args.wheelhouse).resolve() if args.wheelhouse else home/'wheelhouse'
    source_args=['--no-index','--find-links',str(wheels)] if wheels.is_dir() else ['--no-cache-dir','--retries','3','--timeout','60']
    run(str(venv/'bin/python'),'-m','pip','install','--disable-pip-version-check','--no-deps',
        *source_args,'-r',str(release/'requirements.lock'))
    run(str(venv/'bin/python'),'-m','pip','check')
    shutil.copytree(PROJECT/'tests',release/'tests',dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__'))
    run(str(venv/'bin/python'),'-m','pytest','tests/test_contracts.py','tests/test_provider.py','tests/test_api_auth.py','-q',cwd=release)
    secrets={}
    for line in env.read_text().splitlines():
        if line and not line.startswith('#'):
            key,value=line.split('=',1); secrets[key]=value
    if args.migrate:
        migration_file=home/'database.env'
        if not migration_file.exists() or migration_file.stat().st_mode & 0o077:
            raise RuntimeError('migration requires private mode-0600 database.env')
        migration=dict(line.split('=',1) for line in migration_file.read_text().splitlines() if line and not line.startswith('#'))
        if not migration.get('LETO_MIGRATION_DATABASE_URL'):
            raise RuntimeError('LETO_MIGRATION_DATABASE_URL is required; runtime role cannot migrate')
        run(str(venv/'bin/python'),'-m','leto.main','-c',str(config),'--migrate',cwd=release,
            env={**os.environ,**secrets,'LETO_DATABASE_URL':migration['LETO_MIGRATION_DATABASE_URL']})
    unit_dir.mkdir(parents=True,exist_ok=True)
    unit=f'''[Unit]
Description=Leto model runtime
After=network-online.target

[Service]
Type=simple
WorkingDirectory={current}
EnvironmentFile={env}
Environment=PYTHONUNBUFFERED=1
ExecStart={venv}/bin/python -m leto.main -c {config}
Restart=on-failure
RestartSec=3
TimeoutStopSec=30
UMask=0077
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=default.target
'''
    old=current.resolve() if current.is_symlink() else None
    old_unit=(unit_dir/unit_name).read_text() if (unit_dir/unit_name).exists() else None
    if old: swap_link(previous,old)
    (unit_dir/unit_name).write_text(unit)
    (release/unit_name).write_text(unit)
    swap_link(current,release)
    try:
        run('systemctl','--user','daemon-reload')
        run('systemctl','--user','enable','--now',unit_name)
        run('systemctl','--user','restart',unit_name)
        health(args.port)
    except Exception:
        if old:
            swap_link(current,old)
            if old_unit: (unit_dir/unit_name).write_text(old_unit)
            run('systemctl','--user','daemon-reload')
            run('systemctl','--user','restart',unit_name)
        else: run('systemctl','--user','stop',unit_name)
        raise
    print('Leto deployed healthy:',release.name)


def swap_link(path,target):
    temp=path.with_name(path.name+'.next')
    temp.unlink(missing_ok=True); temp.symlink_to(target); temp.replace(path)


def health(port):
    for _ in range(30):
        try:
            with urllib.request.urlopen(f'http://127.0.0.1:{port}/health/ready',timeout=2) as r:
                if r.status==200: return
        except Exception: pass
        time.sleep(1)
    raise RuntimeError('Leto readiness failed')


if __name__=='__main__': main()
