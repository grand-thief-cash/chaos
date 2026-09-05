# Production topology

This file contains non-secret defaults only.

| Role | Default | Purpose |
| --- | --- | --- |
| Production application SSH | `machine@192.168.31.72` | Cronjob API, container versions, PhoenixA config metadata, MinIO summary |
| Production database SSH | `machine@192.168.31.35` | Read-only `psql` execution on the database host |
| Cronjob API from application host | `http://127.0.0.1:8082` | Task definitions and recent runs |
| PhoenixA config | `/home/machine/data_volume/phoenixA/config/config.yaml` | PostgreSQL host, port, user, database, and transient password lookup |
| MinIO container/bucket | `minio-server`, `chaos-prod` | Research-report object count and size |

## Authentication

The runner invokes the system `ssh` executable twice. Authentication must already work through an SSH agent or inherited `SSH_ASKPASS` variables. The runner reads the PostgreSQL security datasource password from the PhoenixA configuration into memory, passes it to a remote read-only `psql` process through standard input, and never writes it into a report.

On Linux/dev-home, when `sshpass` is installed, the runner automatically uses the value already exported as `CHAOS_SSH_PASSWORD` through `sshpass -e`. Prompt for it outside the command line so it is not stored in shell history:

```bash
read -rsp 'SSH password: ' CHAOS_SSH_PASSWORD && echo
export CHAOS_SSH_PASSWORD
python app/tools/py/skills/risk-data-production-acceptance/scripts/validate_risk_data.py
unset CHAOS_SSH_PASSWORD
```

Example PowerShell session when the operator already has an approved local askpass helper:

```powershell
$env:SSH_ASKPASS = 'C:\path\to\approved-askpass.cmd'
$env:SSH_ASKPASS_REQUIRE = 'force'
$env:DISPLAY = 'codex'
python app/tools/py/skills/risk-data-production-acceptance/scripts/validate_risk_data.py
```

Do not add a password literal to this example or to the skill package.

## Overrides

Use `--app-host`, `--db-ssh-host`, `--cronjob-url`, `--phoenix-config`, `--minio-container`, and `--minio-bucket` when topology changes. The database connection metadata is normally discovered from PhoenixA config; `--db-ssh-host` only overrides the SSH destination.
