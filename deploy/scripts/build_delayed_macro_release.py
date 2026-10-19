"""Build only committed delayed-macro-fact changes; reuse unchanged runtime revisions."""
import argparse
import subprocess
import build_macro_change_release as pipeline
import build_fed_policy_release as metadata

VERSIONS={'phoenixa':'1.53.1','artemis':'0.70.0','aegis':'0.14.0','cthulhu':'0.51.1'}
BASE_IMAGES={'phoenixa':'phoenixa:v1.53.0','artemis':'artemis:v0.70.0','aegis':'aegis:v0.14.0'}
REUSED={'artemis':'b0535cca7ca2e73069e7ad15cdf4fa96c82d7e3a','aegis':'b0535cca7ca2e73069e7ad15cdf4fa96c82d7e3a'}

def configure():
    pipeline.VERSIONS=dict(VERSIONS);pipeline.BASE_IMAGES=dict(BASE_IMAGES);pipeline.REUSED_COMPONENTS=dict(REUSED)
    metadata.VERSIONS=dict(VERSIONS)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--commit',required=True);args=parser.parse_args()
    configure()
    revision=subprocess.check_output(['git','rev-parse',args.commit],cwd=pipeline.base.ROOT,text=True).strip()
    metadata.seal_frontend_metadata(pipeline.build(revision))
