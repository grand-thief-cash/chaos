"""Build the committed quantitative macro release; no service/DB mutations."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import subprocess
import tarfile

import deploy_macro_release as base

VERSIONS = {'phoenixa':'1.52.3', 'artemis':'0.69.0', 'aegis':'0.13.0', 'cthulhu':'0.50.1'}
BASE_IMAGES = {'phoenixa':'phoenixa:v1.52.2', 'artemis':'artemis:v0.68.2', 'aegis':'aegis:v0.13.0'}
REUSED_COMPONENTS = {'aegis':'8af5a71b48d150c333e08cf59d127296b0f98673','cthulhu':'a9ec6bd75ff94a11bc1ffa6ee55ca1a95eed63cc'}
TESTS = ['test_cpi_release_sources.py', 'test_employment_release_sources.py', 'test_economic_release_sources.py', 'test_macro_sources.py',
         'test_us_risk_sources.py', 'test_cfi_dollar.py', 'test_us_recent_history.py', 'test_ft_rates.py', 'test_risk_data_tasks.py']


def verify_reused_components(commit):
    for name, revision in REUSED_COMPONENTS.items():
        path = 'app/projects/' + name
        changed=subprocess.check_output(['git','diff','--name-only',revision,commit,'--',path],cwd=base.ROOT,text=True).splitlines()
        # Test/replay tools are not part of the running Aegis package/image.
        # Every other project path, including runtime config and dependencies,
        # must remain byte-identical to the running accepted revision.
        if name=='aegis':
            changed=[p for p in changed if not p.startswith((path+'/tools/',path+'/tests/')) and p!=path+'/CHANGELOG']
        if changed:raise ValueError('Reused component runtime source changed: '+name+': '+str(changed))


def build(commit):
    verify_reused_components(commit)
    # The artifact's version must belong to the exact requested Git revision.
    for name, version in VERSIONS.items():
        project = 'phoenixA' if name == 'phoenixa' else name
        changelog = subprocess.check_output(['git', 'show', commit+':app/projects/'+project+'/CHANGELOG'], cwd=base.ROOT).decode()
        if changelog.splitlines()[:2] != ['# VERSION', 'v'+version]:
            raise ValueError('Release version differs from committed changelog: '+name)
    base.VERSIONS = {name:value for name,value in VERSIONS.items() if name != 'cthulhu'}
    destination, package, frontend_hash = base.build(commit)
    source, payload = destination/'source', destination/'payload'
    env = dict(os.environ, PYTHONPATH=str(source/'app/projects/artemis'))
    subprocess.run([str(base.ROOT/'venv/bin/python'), '-m', 'pytest',
                    *[str(Path('app/projects/artemis/tests')/name) for name in TESTS], '-q'],
                   cwd=source, env=env, check=True)
    for name, image in BASE_IMAGES.items():
        dockerfile = payload/('Dockerfile.'+name)
        dockerfile.write_text('FROM '+image+'\n'+dockerfile.read_text().split('\n',1)[1])
    with tarfile.open(package, 'w:gz') as archive:
        for path in payload.iterdir():
            archive.add(path, arcname=path.name)
    manifest = {'passed':True, 'commit':commit, 'versions':VERSIONS, 'base_images':BASE_IMAGES,
                'source':str(source), 'directory':str(destination), 'package':str(package),
                'package_sha256':hashlib.sha256(package.read_bytes()).hexdigest(),
                'frontend_sha256':frontend_hash,
                'app_tree':subprocess.check_output(['git','rev-parse',commit+':app'],cwd=base.ROOT,text=True).strip(),
                'component_revisions':{name:REUSED_COMPONENTS.get(name,commit) for name in VERSIONS},
                'scope':'clean committed full Go/Aegis regressions, related Artemis tests and production UI build; no deployment'}
    for path in (destination/'release-manifest.json', base.ROOT/'logs/macro-changes-release-latest.json'):
        path.write_text(json.dumps(manifest,indent=2)+'\n')
    print('MACRO_CHANGE_ARTIFACT_READY',json.dumps(manifest),flush=True)
    return manifest


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--commit',required=True)
    args=parser.parse_args()
    revision=subprocess.check_output(['git','rev-parse',args.commit],cwd=base.ROOT,text=True).strip()
    build(revision)
