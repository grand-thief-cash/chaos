from datetime import datetime,timezone
from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import deploy_delayed_macro_release as deploy

class Cursor:
    def __init__(self,rows):self.rows=rows
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def execute(self,*args):pass
    def fetchall(self):return self.rows
class Connection:
    def __init__(self,rows):self.rows=rows;self.readonly=False;self.closed=False
    def set_session(self,**kwargs):self.readonly=kwargs['readonly']
    def cursor(self):return Cursor(self.rows)
    def close(self):self.closed=True

def quote(age=10800,source='2026-10-19T12:00:00Z'):
    at=datetime.fromisoformat(source.replace('Z','+00:00'))
    evaluated=datetime(2026,10,19,15,0,tzinfo=timezone.utc)
    return at,evaluated,evaluated,{'frequency':'quote','source_at':source,'source_date':'2026-10-19','source_age_seconds':age}

def test_acceptance_keeps_a_realistically_delayed_fact_without_ninety_minute_gate(monkeypatch):
    conn=Connection([quote()]);monkeypatch.setattr(deploy.shared,'connect',lambda cfg:conn)
    result=deploy.new_macro_facts({},datetime.now(timezone.utc))
    assert result['new_macro_notices_checked']==1 and result['actual_crossing_observed']
    assert conn.readonly and conn.closed

@pytest.mark.parametrize('change',[{'age':10799},{'source':'2026-10-18T12:00:00Z'},{'source':'2026-10-19T16:00:00Z'}])
def test_acceptance_rejects_inconsistent_clocks_and_prior_session_quotes(monkeypatch,change):
    conn=Connection([quote(**change)]);monkeypatch.setattr(deploy.shared,'connect',lambda cfg:conn)
    with pytest.raises(ValueError):deploy.new_macro_facts({},datetime.now(timezone.utc))
    assert conn.readonly and conn.closed

def test_date_only_daily_fact_is_not_given_an_intraday_source_clock(monkeypatch):
    conn=Connection([(None,datetime.now(timezone.utc),datetime.now(timezone.utc),{'frequency':'daily'})])
    monkeypatch.setattr(deploy.shared,'connect',lambda cfg:conn)
    assert deploy.new_macro_facts({},datetime.now(timezone.utc))['new_macro_notices_checked']==1
    assert conn.readonly and conn.closed
