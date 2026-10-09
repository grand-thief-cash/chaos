"""Create/enable only the Company Quality share-history job; never trigger it.

Run explicitly with --apply after deploying the equity download implementation.
Reads existing jobs first and refuses to replace a conflicting schedule.
"""
import argparse
import json

import httpx


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--cronjob-url', required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    name = 'stock_zh_a_equity_structure_weekly'
    task = {
        'name': name,
        'description': 'AmazingData share history for Company Quality EPS evidence; bounded idempotent full-history replay.',
        'cron_expr': '0 0 4 * * 6', 'timezone': 'Asia/Shanghai',
        'exec_type': 'ASYNC', 'method': 'POST', 'target_service': 'artemis',
        'target_path': '/tasks/run/STOCK_ZH_A_EQUITY_STRUCTURE',
        'headers_json': '{}', 'body_template': json.dumps({
            'exchanges': ['SH', 'SZ'], 'start_date': '2010-01-01', 'end_date': None,
            'codes_per_child': 50, 'child_timeout_seconds': 900,
            'child_interval_seconds': 1, 'amazing_data_query_max_attempts': 3,
            'amazing_data_query_initial_backoff_seconds': 5,
            'amazing_data_query_max_backoff_seconds': 60,
        }),
        'retry_policy_json': '{"max_attempts":1}', 'max_concurrency': 1,
        'concurrency_policy': 'SKIP', 'callback_method': 'POST',
        'callback_timeout_sec': 43200, 'overlap_action': 'SKIP', 'failure_action': 'RUN_NEW',
    }
    with httpx.Client(base_url=args.cronjob_url.rstrip('/'), timeout=30) as client:
        response = client.get('/api/v1/tasks', params={'name': name, 'limit': 500})
        response.raise_for_status()
        found = [t for t in response.json()['items'] if t['name'] == name]
        if len(found) > 1:
            raise RuntimeError('Duplicate names; inspect before writing')
        if found and any(found[0].get(k) != task[k] for k in ('target_path', 'cron_expr', 'target_service')):
            raise RuntimeError('Existing schedule conflicts; refusing to overwrite')
        print(json.dumps({'plan': task, 'existing_id': found[0]['id'] if found else None}, indent=2))
        if not args.apply:
            return
        if not found:
            response = client.post('/api/v1/tasks', json=task)
            response.raise_for_status()
            found = [response.json()]
        task_id = found[0]['id']
        response = client.patch(f'/api/v1/tasks/{task_id}/enable')
        response.raise_for_status()
        response = client.get(f'/api/v1/tasks/{task_id}')
        response.raise_for_status()
        saved = response.json()
        if saved['status'] != 'ENABLED' or saved['max_concurrency'] != 1:
            raise RuntimeError('Schedule acceptance failed')
        print(json.dumps({'task_id': task_id, 'status': saved['status'], 'cron_expr': saved['cron_expr']}))


if __name__ == '__main__':
    main()
