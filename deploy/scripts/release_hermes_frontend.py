#!/usr/bin/env python3
"""Publish the sealed Cthulhu Hermes overlay; preserve the former browser tree."""
from pathlib import Path
import argparse
import hashlib
import json
import tarfile
import requests

from deploy_hermes import Remote, DEPLOY

ACTIVE='/home/machine/data_volume/nginx/html/browser'
PARENT='/home/machine/data_volume/nginx/html'

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest',required=True)
    parser.add_argument('--activate',action='store_true')
    args=parser.parse_args()
    manifest=json.loads(Path(args.manifest).read_text())
    archive=Path(manifest['artifact'])
    digest=hashlib.sha256(archive.read_bytes()).hexdigest()
    if digest!=manifest['artifact_sha256']:
        raise ValueError('frontend archive does not match its sealed manifest')
    with tarfile.open(archive) as bundle:
        for member in bundle.getmembers():
            path=Path(member.name)
            if path.is_absolute() or '..' in path.parts or path.parts[0]!='browser' or member.issym() or member.islnk():
                raise ValueError('frontend archive escapes browser tree')
    remote=Remote('192.168.31.72')
    try:
        stage=PARENT+'/.hermes-frontend-'+digest[:12]
        backup=PARENT+'/.browser-before-hermes-'+digest[:12]
        release=DEPLOY+'/frontend-'+digest[:12]
        remote.command(['mkdir','-p',stage,release])
        remote.sftp.put(str(archive),release+'/frontend.tar.gz')
        remote.write(release+'/manifest.json',json.dumps(manifest,indent=2)+'\n')
        remote.command(['tar','-xzf',release+'/frontend.tar.gz','-C',stage],timeout=90)
        remote.write(release+'/file-hashes.json',json.dumps(manifest['files']))
        verify="""import hashlib,json,pathlib,sys
root=pathlib.Path(sys.argv[1]); hashes=json.loads(pathlib.Path(sys.argv[2]).read_text())
for name,expected in hashes.items():
 p=root/name
 assert p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest()==expected,name
print(json.dumps({'verified_files':len(hashes)}))
"""
        print(remote.command(['python3','-c',verify,stage+'/browser',release+'/file-hashes.json']).strip())
        if not args.activate:
            print(json.dumps({'prepared':release,'archive_sha256':digest}));return
        # Readiness and the exact old index guard the final publication mutation.
        health=json.loads(remote.command(['curl','--fail','-s','http://127.0.0.1:8090/health/ready']))
        assert health['status']=='ready'
        expected_old=manifest['baseline']['production_index_sha256']
        old_hash=remote.command(['sha256sum',ACTIVE+'/index.html']).split()[0]
        if old_hash!=expected_old:
            raise RuntimeError('active frontend changed after the audited baseline; publication refused')
        switch="""from pathlib import Path
import os,shutil,sys,json
active,new,backup=map(Path,sys.argv[1:4])
assert active.parent==backup.parent and new.parent.parent==active.parent
assert active.is_dir() and new.is_dir() and not backup.exists()
# Existing tabs can still load their original content-hashed resources after switching index.
for old in active.iterdir():
 if old.is_file() and old.suffix in ('.js','.css','.map') and not (new/old.name).exists():shutil.copy2(old,new/old.name)
os.rename(active,backup)
try:os.rename(new,active)
except BaseException:
 os.rename(backup,active);raise
print(json.dumps({'active':str(active),'backup':str(backup)}))
"""
        value=json.loads(remote.command(['python3','-c',switch,ACTIVE,stage+'/browser',backup]))
        try:
            assert requests.get('http://192.168.31.72:8083/agent-research',timeout=20).status_code==200
            actual=requests.get('http://192.168.31.72:8083/index.html',timeout=20).content
            assert hashlib.sha256(actual).hexdigest()==manifest['files']['index.html']
            for name,expected in manifest['files'].items():
                response=requests.get('http://192.168.31.72:8083/'+name,timeout=20);response.raise_for_status()
                assert hashlib.sha256(response.content).hexdigest()==expected,name
        except BaseException:
            rollback="""from pathlib import Path
import os,sys
active,backup,rejected=map(Path,sys.argv[1:4])
os.rename(active,rejected)
try:os.rename(backup,active)
except BaseException:os.rename(rejected,active);raise
"""
            remote.command(['python3','-c',rollback,ACTIVE,backup,stage+'/rejected-browser'])
            raise
        value.update(version=manifest['version'],artifact_sha256=digest,verified_files=len(manifest['files']))
        remote.write(release+'/acceptance.json',json.dumps(value,indent=2)+'\n')
        print(json.dumps(value))
    finally:
        remote.close()

if __name__=='__main__':main()
