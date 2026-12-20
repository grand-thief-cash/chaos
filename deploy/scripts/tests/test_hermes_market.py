from pathlib import Path
import sys

import yaml

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from deploy_hermes import render_unified_compose


def test_market_mounts_preserve_original_service():
    def service(active):
        result=yaml.safe_load(render_unified_compose("test","/release","/operator.env",market=active))
        assert list(result["services"])==["hermes"]
        return result["services"]["hermes"]
    original=service(False)
    merged=service(True)
    assert original["user"]=="1000:1000" and original["command"][2]=="uvicorn"
    assert merged["command"][2]=="hermes_research.us_io"
    assert merged["command"][3:]==original["command"][3:]
    for key in ["ports","image","networks","read_only","cap_drop","security_opt","env_file"]:
        assert merged[key]==original[key]
    assert merged["cap_add"]==["SETUID"]
    mounts=merged["volumes"][len(original["volumes"]):]
    assert [m.split(":")[1] for m in mounts if not m.endswith(":ro")]==["/state"]
    assert any(m.endswith(":/input/reports:ro") for m in mounts)
    assert any(m.endswith(":/run/us-store.json:ro") for m in mounts)


def test_prepare_supplies_verified_private_stdin(tmp_path,monkeypatch):
    import os
    import subprocess
    import pytest
    import prepare_hermes_market as prep

    if os.getuid()!=1000 or os.getgid()!=1000:
        pytest.skip("Host permissions test requires the deployment account")
    monkeypatch.setattr(prep.Path,"home",lambda:tmp_path)
    market=tmp_path/"docker_deploy/hermes/market"
    market.parent.mkdir(parents=True)
    for name in ("reports","sec","agent"):
        (tmp_path/"data_volume/us-research"/name).mkdir(mode=0o700,parents=True)
    file=tmp_path/".config/chaos/us-research/report-store.json"
    file.parent.mkdir(parents=True)
    file.write_bytes(b'{"bucket":"chaos-us-research"}')
    file.chmod(0o600)
    run=subprocess.run
    monkeypatch.setattr(prep.subprocess,"check_output",lambda *a,**kw:"image")
    def simulate(args,*,input,check):
        import sys
        assert "-i" in args and input==file.read_bytes()
        app=args[-1].replace("/vault/store.json",str(market/"store.json"))
        return run([sys.executable,"-c",app],input=input,check=check)
    monkeypatch.setattr(prep.subprocess,"run",simulate)
    market.mkdir(mode=0o750)
    (market/"store.json").touch(mode=0o400)
    prep.prepare()
    prep.prepare()
    assert (market/"store.json").read_bytes()==file.read_bytes()
    assert (market/"store.json").stat().st_mode & 0o777 == 0o400
