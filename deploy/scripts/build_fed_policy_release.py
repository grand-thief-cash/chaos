"""Build the committed official-policy release using the accepted build pipeline."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tarfile
import build_macro_change_release as pipeline

VERSIONS = {'phoenixa': '1.53.0', 'artemis': '0.70.0', 'aegis': '0.14.0', 'cthulhu': '0.51.0'}
BASE_IMAGES = {'phoenixa': 'phoenixa:v1.52.3', 'artemis': 'artemis:v0.69.0', 'aegis': 'aegis:v0.13.0'}


def configure():
    pipeline.VERSIONS = dict(VERSIONS)
    pipeline.BASE_IMAGES = dict(BASE_IMAGES)
    pipeline.REUSED_COMPONENTS = {}
    pipeline.TESTS = list(dict.fromkeys([*pipeline.TESTS, 'test_fed_policy_sources.py']))


def seal_frontend_metadata(manifest):
    """Package the full release identity before old cached assets are retained."""
    if not manifest.get('passed') or manifest['versions'] != VERSIONS:
        raise ValueError('Wrong policy artifact')
    directory = Path(manifest['directory']).resolve()
    directory.relative_to((pipeline.base.ROOT / 'logs').resolve())
    package = Path(manifest['package']).resolve()
    if package.parent != directory or hashlib.sha256(package.read_bytes()).hexdigest() != manifest['package_sha256']:
        raise ValueError('Unverified package')
    browser = directory / 'payload/browser'
    if hashlib.sha256((browser / 'index.html').read_bytes()).hexdigest() != manifest['frontend_sha256']:
        raise ValueError('Frontend index differs')
    (browser / 'macro-frontend-release.json').write_text(json.dumps({'version': VERSIONS['cthulhu'], 'commit': manifest['commit']}) + '\n')
    with tarfile.open(package, 'w:gz') as archive:
        for path in (directory / 'payload').iterdir():
            archive.add(path, arcname=path.name)
    manifest = {**manifest, 'package_sha256': hashlib.sha256(package.read_bytes()).hexdigest(),
                'frontend_metadata': {'version': VERSIONS['cthulhu'], 'commit': manifest['commit']}}
    for path in (directory / 'release-manifest.json', pipeline.base.ROOT / 'logs/macro-changes-release-latest.json'):
        path.write_text(json.dumps(manifest, indent=2) + '\n')
    return manifest


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--commit')
    parser.add_argument('--seal-manifest', type=Path)
    args = parser.parse_args()
    configure()
    if bool(args.commit) == bool(args.seal_manifest):
        parser.error('Choose committed build or metadata sealing of an already tested artifact')
    if args.seal_manifest:
        manifest = json.loads(args.seal_manifest.read_text())
    else:
        revision = subprocess.check_output(['git', 'rev-parse', args.commit], cwd=pipeline.base.ROOT, text=True).strip()
        manifest = pipeline.build(revision)
    print('POLICY_ARTIFACT_SEALED', json.dumps(seal_frontend_metadata(manifest)), flush=True)
