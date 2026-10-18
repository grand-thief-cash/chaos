"""Build a clean, committed US risk release on142 for deployment to72.

No running service or database is changed by this command.
"""
from pathlib import Path
import argparse
import hashlib
import json
import os
import subprocess
import tarfile

import deploy_macro_release as legacy

VERSIONS={'phoenixa':'1.51.1','artemis':'0.67.1','aegis':'0.11.1','cthulhu':'0.48.1'}
BASE_IMAGES={'phoenixa':'phoenixa:v1.51.0','artemis':'artemis:v0.67.0','aegis':'aegis:v0.11.0'}

def build(commit):
    legacy.VERSIONS={key:value for key,value in VERSIONS.items() if key!='cthulhu'}
    destination,package,frontend_hash=legacy.build(commit)
    source=destination/'source';payload=destination/'payload'
    env=dict(os.environ,PYTHONPATH=str(source/'app/projects/artemis'))
    subprocess.run([str(legacy.ROOT/'venv/bin/python'),'-m','pytest',
        'app/projects/artemis/tests/test_us_recent_history.py','app/projects/artemis/tests/test_us_risk_sources.py',
        'app/projects/artemis/tests/test_cpi_release_sources.py','app/projects/artemis/tests/test_ft_rates.py','-q'],cwd=source,env=env,check=True)
    for name,base in BASE_IMAGES.items():
        path=payload/('Dockerfile.'+name)
        text=path.read_text();text='FROM '+base+'\n'+text.split('\n',1)[1]
        path.write_text(text)
    # New version extends the currently deployed images with the exact tested
    # application snapshot. Existing dependencies/config mounts stay available.
    with tarfile.open(package,'w:gz') as archive:
        for path in payload.iterdir():archive.add(path,arcname=path.name)
    manifest={'commit':commit,'versions':VERSIONS,'base_images':BASE_IMAGES,'source':str(source),
              'directory':str(destination),'package':str(package),'frontend_sha256':frontend_hash,
              'package_sha256':hashlib.sha256(package.read_bytes()).hexdigest(),
              'app_tree':subprocess.check_output(['git','rev-parse',commit+':app'],cwd=legacy.ROOT,text=True).strip(),
              'passed':True,'scope':'clean committed build/tests only; no deployment/database mutation'}
    (destination/'release-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    (legacy.ROOT/'logs/us-risk-release-latest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print('RELEASE_ARTIFACT_READY',json.dumps(manifest),flush=True)
    return manifest

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--commit',required=True);args=parser.parse_args()
    commit=subprocess.check_output(['git','rev-parse',args.commit],cwd=legacy.ROOT,text=True).strip();build(commit)
