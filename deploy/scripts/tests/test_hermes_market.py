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
