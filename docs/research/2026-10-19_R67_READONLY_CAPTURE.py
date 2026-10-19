from datetime import datetime,timezone,timedelta
from decimal import Decimal
from pathlib import Path
import json,sys
sys.path.insert(0,str(Path('deploy/scripts').resolve()))
from deploy_ft_rate_patch import db_config,connect
out=Path('logs/macro-r67-production-receipts');out.mkdir(mode=0o700,exist_ok=False)
conn=connect(db_config('prod'))
try:
 conn.set_session(readonly=True,isolation_level='REPEATABLE READ')
 with conn.cursor() as c:
  c.execute("SET LOCAL statement_timeout='20s'")
  c.execute('SELECT current_timestamp, current_setting(\'transaction_read_only\'),current_database()');stamp,ro,database=c.fetchone()
  assert ro=='on' and database=='security_prod'
  since=stamp-timedelta(days=3)
  c.execute("SELECT observation_id,stream_key,metric,source,provider_identity,frequency,observation_date,source_at,first_seen_at,received_at,value,unit,baseline_value,baseline_kind,baseline_date,published_day_change_pp FROM ods.us_risk_observation WHERE metric IN ('US2Y','US10Y','US30Y','BRENT','DXY') AND first_seen_at>=%s AND first_seen_at<=%s AND received_at<=%s ORDER BY first_seen_at,received_at,observation_id LIMIT 50001",(since,stamp,stamp))
  columns=[r.name for r in c.description];rows=[dict(zip(columns,r))for r in c.fetchall()];assert len(rows)<50001
  c.execute('SELECT cursor_key,ruleset_version,last_observation_id,source_session,max_up_level,max_down_level,updated_at FROM dwd.macro_change_cursor ORDER BY cursor_key');columns=[r.name for r in c.description];cursors=[dict(zip(columns,r))for r in c.fetchall()]
  c.execute("SELECT notice_id,event_key,kind,metric,source_session,source_at,input_observation_id,evaluated_at,received_at,evidence FROM dwd.us_risk_event_notice WHERE kind='MACRO_CHANGE' AND received_at>=%s AND received_at<=%s ORDER BY evaluated_at,notice_id",(since,stamp));columns=[r.name for r in c.description];notices=[dict(zip(columns,r))for r in c.fetchall()]
 def encode(x):
  if isinstance(x,Decimal):return str(x)
  if hasattr(x,'isoformat'):return x.isoformat()
  raise TypeError(type(x).__name__)
 result={'database':'security_prod','transaction_read_only':ro,'captured_at':stamp,'window_start':since,'observations':rows,'cursors':cursors,'notices':notices}
 (out/'capture.json').write_text(json.dumps(result,default=encode,indent=2,ensure_ascii=False)+'\n')
 print(json.dumps({'captured_at':stamp.isoformat(),'transaction_read_only':ro,'observations':len(rows),'cursors':len(cursors),'macro_notices':len(notices),'by_stream':{str(k):sum((r['metric'],r['source'],r['provider_identity'],r['frequency'])==k for r in rows)for k in sorted({(r['metric'],r['source'],r['provider_identity'],r['frequency'])for r in rows})}},indent=2))
finally:conn.close()
