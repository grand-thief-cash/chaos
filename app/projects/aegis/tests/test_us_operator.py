import json
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from aegis.application import us_operator as op


def test_private_workbench_opt_in_and_operator_binding(tmp_path,monkeypatch):
    app=FastAPI()
    app.post("/review")(op.operator)
    monkeypatch.setattr(op,"home",lambda:tmp_path)
    token="x"*40
    headers={"Origin":"https://desk.test","X-Chaos-Review":token}
    rule=dict(action="REGISTER",rule_id="demo",reason="test",reference="ref",function="TRADING",
              condition="outage",operator="desk",recovery_source="desk",release_condition="confirmed")
    c=TestClient(app,base_url="https://local.test",headers=headers)
    assert c.post("/review",json=rule).status_code == 403
    config=tmp_path/"operator.json"
    config.write_text(json.dumps(dict(reviewer="test",origin=headers["Origin"],token=token)))
    config.chmod(0o600)
    assert c.post("/review",json=rule,headers={"Origin":"https://elsewhere.test"}).status_code==403
    assert c.post("/review",json=rule,headers={"X-Chaos-Review":"wrong"}).status_code==403
    assert c.post("/review",json=dict(rule,reviewer="another")).status_code==422
    assert not (tmp_path/"system-reviews.jsonl").exists()
    reply=c.post("/review",json=rule)
    assert reply.json()["history"][0]["reviewer"]=="test" and token not in reply.text
    assert reply.headers["cache-control"]=="no-store"
    item=dict(rule_id="demo",event_id="a",reason="review",reference="ref")
    for action in ("REQUEST","DISPUTE","CORRECT"):
        assert c.post("/review",json=dict(item,action=action)).json()["audit"]["pending"]==1
    reply=c.post("/review",json=dict(item,action="NARROW",scope="SPY"))
    assert reply.json()["audit"]["pending"]==0
    assert c.post("/review",json=dict(item,action="REJECT")).status_code==422
    assert len(c.post("/review",json=dict(action="HISTORY")).json()["history"])==5
    with pytest.raises(op.HTTPException):
        op.authenticate(tmp_path,headers["Origin"],token,False,False)
