"""Configure US macro fact collectors after service/data acceptance."""
import argparse
import json
import time
import requests

PLANS=[('us_risk_quotes','US_RISK_REFRESH','quotes','*/30 * * * * *'),
       ('us_risk_curve','US_RISK_REFRESH','daily','0 7 * * * *'),
       ('us_risk_cpi_calendar','CPI_RELEASE_REFRESH','calendar','0 11 */6 * * *'),
       ('us_risk_cpi_window','CPI_RELEASE_REFRESH','window','*/15 * * * * *'),
       ('us_risk_jobs_calendar','EMPLOYMENT_RELEASE_REFRESH','calendar','0 13 */6 * * *'),
       ('us_risk_jobs_window','EMPLOYMENT_RELEASE_REFRESH','window','*/15 * * * * *'),
       ('us_risk_daily_history','US_RISK_REFRESH','recent','0 17 * * * *'),
       ('us_risk_rate_quotes','US_RISK_REFRESH','rate_quotes','0 */5 * * * *')]

def configure(host,enable=False,verify=False):
    if host not in ('192.168.31.142','192.168.31.72'):raise ValueError('Unknown deployment host')
    base=f'http://{host}:8082/api/v1'
    def call(method,path,**kwargs):
        response=requests.request(method,base+path,timeout=15,**kwargs);response.raise_for_status()
        return response.json() if response.content else {}
    tasks={row['name']:row for row in call('GET','/tasks/?limit=200')['items']}
    result={}
    for name,code,scope,cron in PLANS:
        previous=tasks.get(name)
        if previous:
            if previous['target_path']!='/tasks/run/'+code or previous['target_service']!='artemis':raise RuntimeError('Reserved name conflict: '+name)
            if previous['cron_expr']!=cron or previous['exec_type']!='ASYNC' or json.loads(previous['body_template'])!={'scope':scope}:raise RuntimeError('Existing task differs: '+name)
            identity=previous['id']
        else:
            body=dict(name=name,description='US risk source facts: '+scope,cron_expr=cron,timezone='Asia/Shanghai',exec_type='ASYNC',method='POST',
                target_service='artemis',target_path='/tasks/run/'+code,headers_json='{}',body_template=json.dumps({'scope':scope}),
                retry_policy_json=json.dumps({'max_attempts':2,'initial_backoff':'60s'}),max_concurrency=1,concurrency_policy='SKIP',
                callback_method='POST',callback_timeout_sec=180,overlap_action='SKIP',failure_action='RUN_NEW')
            created=call('POST','/tasks',json=body,allow_redirects=False);identity=created.get('id') or created['data']['id']
        call('PATCH',f'/tasks/{identity}/disable')
        result[name]={'task_id':identity,'cron':cron,'scope':scope,'previous_status':previous.get('status') if previous else None}
        if verify:
            run=call('POST',f'/tasks/{identity}/trigger',json={})['run_id']
            print('VERIFY_COLLECTOR',host,name,identity,run,flush=True)
            deadline=time.monotonic()+150
            while time.monotonic()<deadline:
                record=call('GET',f'/runs/{run}')
                if record['status'] in ('SUCCESS','FAILED','TIMEOUT','CANCELED','SKIPPED'):break
                time.sleep(1)
            result[name].update(run_id=run,status=record['status'])
            if record['status'] not in ('SUCCESS','SKIPPED'):raise RuntimeError('Collector acceptance failed; left disabled: '+name)
        if enable:call('PATCH',f'/tasks/{identity}/enable')
        result[name]['enabled']=enable
    return result

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--host',required=True);parser.add_argument('--enable',action='store_true');parser.add_argument('--verify',action='store_true')
    args=parser.parse_args();print(json.dumps(configure(args.host,args.enable,args.verify),indent=2))
