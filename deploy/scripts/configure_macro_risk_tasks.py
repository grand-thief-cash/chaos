"""Create only macro monitor jobs; explicitly enable after service validation."""

import argparse
import json
import requests


def configure(host, enable=False, trigger=False):
    base = f"http://{host}:8082/api/v1/tasks"
    response = requests.get(base + "/?limit=200", timeout=15)
    response.raise_for_status()
    tasks = {row["name"]: row for row in response.json()["items"]}
    ids = {}
    for scope, cron in [("quotes", "0 * * * * *"), ("full", "0 5 6,22 * * *")]:
        name = "macro_risk_" + scope
        task = tasks.get(name)
        if task:
            if task["target_path"] != "/tasks/run/MACRO_RISK_REFRESH":
                raise RuntimeError("Unexpected task with reserved name")
            identity = task["id"]
            if task["exec_type"] != "ASYNC":
                fields = (
                    "name",
                    "description",
                    "cron_expr",
                    "timezone",
                    "exec_type",
                    "method",
                    "target_service",
                    "target_path",
                    "headers_json",
                    "body_template",
                    "retry_policy_json",
                    "max_concurrency",
                    "concurrency_policy",
                    "callback_method",
                    "callback_timeout_sec",
                    "overlap_action",
                    "failure_action",
                    "status",
                    "version",
                )
                updated = {key: task[key] for key in fields if key in task}
                updated["exec_type"] = "ASYNC"
                updated["max_concurrency"] = 1
                response = requests.patch(
                    f"{base}/{identity}", json=updated, timeout=15
                )
                response.raise_for_status()
        else:
            body = dict(
                name=name,
                description="Brent / US10Y / US CPI monitoring",
                cron_expr=cron,
                timezone="Asia/Shanghai",
                exec_type="ASYNC",
                method="POST",
                target_service="artemis",
                target_path="/tasks/run/MACRO_RISK_REFRESH",
                headers_json="{}",
                body_template=json.dumps({"scope": scope}),
                retry_policy_json=json.dumps(
                    {"max_attempts": 2, "initial_backoff": "60s"}
                ),
                max_concurrency=1,
                concurrency_policy="SKIP",
                callback_method="POST",
                callback_timeout_sec=180,
                overlap_action="SKIP",
                failure_action="RUN_NEW",
            )
            response = requests.post(base, json=body, timeout=15, allow_redirects=False)
            response.raise_for_status()
            created = response.json()
            identity = created.get("id") or created["data"]["id"]
        ids[scope] = identity
        if enable:
            response = requests.patch(f"{base}/{identity}/enable", timeout=15)
            response.raise_for_status()
        print(name, identity, "ENABLED" if enable else "created/reused", flush=True)
    if trigger:
        response = requests.post(f'{base}/{ids["full"]}/trigger', json={}, timeout=15)
        response.raise_for_status()
        print("FULL_TRIGGER", response.status_code, flush=True)
    return ids


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--host", required=True, choices=["192.168.31.142", "192.168.31.72"]
    )
    parser.add_argument("--enable", action="store_true")
    parser.add_argument("--trigger", action="store_true")
    args = parser.parse_args()
    configure(args.host, args.enable, args.trigger)
