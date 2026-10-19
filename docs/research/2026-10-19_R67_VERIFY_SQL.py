from pathlib import Path
from datetime import datetime
import hashlib,json,sys
sys.path.insert(0,str(Path('deploy/scripts').resolve()))
from deploy_ft_rate_patch import db_config,connect
raw=Path('logs/macro-r67-production-receipts/capture.json');payload=json.loads(raw.read_text())
audit=Path('logs/macro-r67-receipt-audit/observation_audit.jsonl')
expected={r['observation_id']:r for r in map(json.loads,audit.read_text().splitlines())}
conn=connect(db_config('prod'))
try:
 conn.set_session(readonly=True)
 with conn.cursor() as c:
  c.execute("SET LOCAL statement_timeout='20s'")
  c.execute("SELECT current_setting('transaction_read_only')");assert c.fetchone()[0]=='on'
  c.execute('''WITH input AS (
   SELECT *,GREATEST(first_seen_at,received_at) AS at FROM ods.us_risk_observation WHERE observation_id=ANY(%s)
  ), computed AS (
   SELECT observation_id,CASE
    WHEN metric IN ('US2Y','US10Y','US30Y') AND unit='percent' THEN COALESCE(published_day_change_pp,value-baseline_value)*100
    WHEN ((metric='BRENT' AND unit='usd_per_barrel') OR (metric='DXY' AND unit='index_points')) AND value>0 AND baseline_value>0 THEN (value/NULLIF(baseline_value,0)-1)*100
    ELSE NULL END AS delta,
    CASE WHEN source_at>at THEN 'source_clock_after_receipt'
    WHEN frequency='quote' AND source_at IS NULL THEN 'missing_source_clock'
    WHEN frequency='quote' AND observation_date::date<>(at AT TIME ZONE 'America/New_York')::date THEN 'other_source_date'
    WHEN frequency='quote' AND at-source_at>interval '90 minutes' THEN 'source_age_over_90min'
    WHEN frequency<>'quote' AND EXTRACT(ISODOW FROM at AT TIME ZONE 'America/New_York') IN (6,7) THEN 'weekend_receipt'
    WHEN frequency<>'quote' AND observation_date::date<(at AT TIME ZONE 'America/New_York')::date-5 THEN 'daily_older_than_5_calendar_days'
    ELSE 'clock_eligible' END AS reason
   FROM input
  ) SELECT observation_id,delta,reason FROM computed ORDER BY observation_id''',(list(expected),))
  rows=c.fetchall();assert len(rows)==len(expected)
  max_error=0.
  for identity,delta,reason in rows:
   item=expected[identity]
   assert reason==item['clock_reason'],identity
   if delta is None:assert not item['movement']['available'],identity
   else:
    error=abs(float(delta)-item['movement']['change']);max_error=max(max_error,error);assert error<1e-10,identity
  c.execute("SELECT count(*) FROM dwd.us_risk_event_notice WHERE kind='MACRO_CHANGE' AND received_at>=%s AND received_at<=%s",(payload['window_start'],payload['captured_at']))
  notices=c.fetchone()[0];assert notices==len(payload['notices'])==0
 proof={'passed':True,'transaction_read_only':True,'observation_arithmetic_and_receipt_reason_rows_checked':len(rows),'max_abs_change_error':max_error,
  'actual_macro_notice_count_rechecked':notices,'method':'Independently computed PostgreSQL NUMERIC source changes and timestamptz/New York receipt eligibility for exact captured observation IDs; no audit tool imports',
  'capture_sha256':hashlib.sha256(raw.read_bytes()).hexdigest(),'observation_audit_sha256':hashlib.sha256(audit.read_bytes()).hexdigest(),
  'sql_auditor_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
 Path('logs/macro-r67-independent-sql-audit.json').write_text(json.dumps(proof,indent=2)+'\n');print(json.dumps(proof,indent=2))
finally:conn.close()
