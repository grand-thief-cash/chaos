"""Build R32 API fixtures from retained source captures; never contact a feed."""
import argparse
import hashlib
import json
from pathlib import Path
import sys


def run(root,output):
    output.mkdir(parents=True,exist_ok=False)
    sys.path.insert(0,str(root/'app/projects/artemis'))
    from artemis.services.us_risk_sources import tencent_rows,brent_rows,curve_rows
    inputs=[]
    def load(path):
        full=root/path;inputs.append(full);return json.loads(full.read_text())
    qfolder=Path('logs/macro-public-risk-r19-fresh-20261018')
    qmeta=load(qfolder/'manifest.json')['qq_quotes']
    qpath=root/qfolder/'qq_quotes.raw';inputs.append(qpath)
    quotes,qe=tencent_rows(qpath.read_bytes().decode('gb18030'),qmeta['received_at'],
                           {'provider_url':'https://qt.gtimg.cn','response_sha256':hashlib.sha256(qpath.read_bytes()).hexdigest()})
    folder=Path('logs/macro-snapshot-fallbacks-20261018')
    meta=load(folder/'manifest.json')
    curve,ce=curve_rows(load(folder/'treasury_curve.raw'),meta['treasury_curve']['received_at'])
    oil=brent_rows(load(folder/'brent.raw'),meta['brent']['received_at'])
    releases=load(Path('logs/macro-r31-cpi-verified-20261018/capture_fixture.json'))['captures']
    specification=load(Path('docs/research/2026-10-18_market_experiments/r32_integration_specification.json'))
    checks={'five_quotes':len(quotes)==5,'all_three_tenors':{r['metric'] for r in curve}=={'US2Y','US10Y','US30Y'},
            'no_parser_errors':not qe and not ce,'one_brent_future':len(oil)==1,'twelve_cpi_versions':len(releases)==12}
    state={'checks':checks,'passed':all(checks.values()),'specification':specification,
           'observation_count':len(quotes)+len(curve)+len(oil),'source_errors':{'tencent':qe,'curve':ce},
           'input_hashes':{str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs},
           'mode':'retained actual-source replay; no network/DB/business writes'}
    (output/'results.json').write_text(json.dumps(state,ensure_ascii=False,indent=2)+'\n')
    (output/'fixture.json').write_text(json.dumps({'observations':quotes+curve+oil,'releases':releases,
                                                'specification':specification},ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(state,ensure_ascii=False,indent=2))
    return 0 if state['passed'] else 1


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,default=Path('.'));p.add_argument('--output',type=Path,required=True)
    args=p.parse_args();raise SystemExit(run(args.root.resolve(),args.output))
