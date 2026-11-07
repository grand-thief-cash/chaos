"""Provision the disabled one-shot quote job used by the dashboard refresh button."""
import argparse
import json
import requests


def configure(host):
    if host not in ('192.168.31.142', '192.168.31.72'):
        raise ValueError('Unknown application host')
    base = f'http://{host}:8082/api/v1'
    def call(method, path, **kwargs):
        response = requests.request(method, base + path, timeout=20, **kwargs)
        response.raise_for_status()
        return response.json()
    jobs = call('GET', '/tasks', params={'limit': 200})['items']
    existing = next((j for j in jobs if j['name'] == 'us_risk_quotes_once'), None)
    if existing:
        job = call('GET', f"/tasks/{existing['id']}")
        if job['exec_type'] != 'ASYNC' or json.loads(job['body_template']) != {'scope': 'quotes'} or job['target_path'] != '/tasks/run/US_RISK_REFRESH' or job['target_service'] != 'artemis':
            raise ValueError('Reserved one-shot task has a different definition')
        return {'task_id': job['id'], 'created': False}
    created = call('POST', '/tasks', json={
        'name': 'us_risk_quotes_once', 'description': 'Manual one-shot US quote refresh',
        'cron_expr': '0 0 0 1 1 *', 'timezone': 'Asia/Shanghai', 'exec_type': 'ASYNC',
        'method': 'POST', 'target_service': 'artemis', 'target_path': '/tasks/run/US_RISK_REFRESH',
        'headers_json': '{}', 'body_template': '{"scope":"quotes"}', 'retry_policy_json': '{}',
        'max_concurrency': 1, 'concurrency_policy': 'SKIP', 'callback_method': 'POST',
        'callback_timeout_sec': 180, 'overlap_action': 'SKIP', 'failure_action': 'RUN_NEW'})
    # Creation defaults to DISABLED: manual triggers work without scheduling a periodic run.
    return {'task_id': created['id'], 'created': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', required=True)
    print(json.dumps(configure(parser.parse_args().host)))
