"""Convert existing high-frequency macro jobs without creating duplicate definitions.

Run on 142 for development acceptance, then 72 after installing LONGRUN support.
Configurations retain source scopes and task IDs. Enable only jobs previously enabled.
"""
import argparse
import json
from pathlib import Path
import requests

LONGRUN_INTERVALS = {
    "macro_risk_quotes": 300,
    "us_risk_quotes": 300,
    "us_risk_rate_quotes": 900,
    "us_risk_cpi_window": 60,
    "us_risk_jobs_window": 60,
    "us_risk_fed_policy": 600,
}
PERIODIC_CRONS = {
    "us_risk_curve": "0 7 */6 * * *",
    "us_risk_daily_history": "0 17 */6 * * *",
}


def configure(host, backup):
    api = f"http://{host}:8082/api/v1/tasks"
    response = requests.get(api + "/", params={"limit": 500}, timeout=20)
    response.raise_for_status()
    tasks = [t for t in response.json()["items"] if t["name"] in LONGRUN_INTERVALS or t["name"] in PERIODIC_CRONS]
    destination = Path(backup)
    if destination.exists():
        raise RuntimeError("Refusing to replace the original task backup")
    destination.write_text(json.dumps(tasks, indent=2))
    destination.chmod(0o600)
    for task in tasks:
        identity, name = task["id"], task["name"]
        if task["status"] == "ENABLED":
            result = requests.patch(f"{api}/{identity}/disable", timeout=20)
            result.raise_for_status()
        update = {k: task[k] for k in ("name", "cron_expr", "timezone", "exec_type", "method", "target_service", "target_path", "headers_json", "body_template", "retry_policy_json", "max_concurrency", "concurrency_policy", "callback_method", "callback_timeout_sec", "overlap_action", "failure_action")}
        if name in LONGRUN_INTERVALS:
            body = json.loads(task["body_template"] or "{}")
            body["longrun"] = {"interval_seconds": LONGRUN_INTERVALS[name]}
            update.update(exec_type="LONGRUN", body_template=json.dumps(body))
        else:
            update["cron_expr"] = PERIODIC_CRONS[name]
        result = requests.put(f"{api}/{identity}", json=update, timeout=20)
        result.raise_for_status()
        if task["status"] == "ENABLED":
            result = requests.patch(f"{api}/{identity}/enable", timeout=20)
            result.raise_for_status()
        print(name, identity, update["exec_type"], LONGRUN_INTERVALS.get(name, update["cron_expr"]), flush=True)
    return tasks


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    parser.add_argument("--backup", required=True)
    options = parser.parse_args()
    configure(options.host, options.backup)
