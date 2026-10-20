# Leto and caller production release

Release versions: Leto **0.1.1**, Atlas **1.1.0**, Artemis **0.71.0**, Cthulhu **0.52.0**.

142 is the source of truth for this release. Its current macro changes are
already committed and must remain in the Artemis and frontend artifacts.
PhoenixA, Aegis and cronjob do not require a binary deployment for Leto.
Atlas has never been installed on72; do not enable new extraction/sampling jobs
as a side effect of installing it. Production sampling remains disabled.

## Build and release

Run `deploy/scripts/release_leto_production.py` on142 with the repository venv.
The script requires pinned SSH host keys for72 and35. Credentials come only
from `CHAOS_DEPLOY_PASSWORD` and `LETO_DB_HOST_PASSWORD`; do not put them in Git,
command arguments or release reports.

1. Commit each service separately, including its version and CHANGELOG.
2. Run `venv/bin/python deploy/scripts/release_leto_production.py --build HEAD`.
   This archives the committed tree, tests all Leto/Atlas/Artemis tests and loopback-only Chromium frontend tests, builds
   production Cthulhu and seals SHA256 hashes for the artifact and every file.
   Atlas's complete installed dependency closure is pinned to matching cached
   platform wheels; missing cached wheels are reconstructed only after all
   installed package RECORD hashes pass verification, with origins recorded; Leto uses its existing lock and wheelhouse. No runtime
   config, raw upstream key, scratch file or untracked source is packaged.
3. Run the same script with `--deploy <printed-manifest-path>`. Build output,
   original container metadata and config backups stay in private directories
   on72. Existing production Artemis config is read there and only its
   `ai_review.runtime_*` fields are changed. Its existing collectors, Redis,
   MinIO, task YAML and source credentials are preserved.

Database configuration adds only the following rule on35, validates all HBA
records and reloads PostgreSQL without restarting it:

```text
hostssl leto leto_prod,leto_prod_migrator 192.168.31.72/32 scram-sha-256
```

Dev access remains limited to142 and the two dev accounts. Production DSNs use
`sslmode=require`; schema migration runs with the production migrator while
the running service receives only the application DSN. Payload encryption,
admin and per-caller tokens are generated independently for production.
The temporary migration env file is removed after migration.

Leto publishes no host port. A dedicated Docker network joins Leto, Atlas,
Artemis and nginx; the frontend entry is
`http://192.168.31.72:8083/leto-runtime/`. Admin APIs still require the independent
admin token, which is never embedded in Cthulhu. Atlas listens on18400, as
already configured by the production frontend. Its MinIO source is the
production bucket, and all output persistence uses production PhoenixA.

## Acceptance and recovery

The deployment gates on database readiness, real synthetic model calls under
both caller policies, API/image versions, published frontend file hashes,
absence of sampling routes, unchanged PhoenixA/Aegis/cronjob container IDs and
all original scheduler task statuses. Actual model names and token usage are
retained in a private report. Existing Artemis work is paused/drained using
the established scheduler release helper, then restored with its original
statuses. No new scheduled tasks are created.

On a deployment failure the script restores the frontend, Artemis config and
image, nginx configuration, then stops new Atlas/Leto containers and restores
paused tasks. Database tables and immutable images are retained for diagnosis.
For a completed release, run `--rollback <rollback-private.json>` using the
snapshot printed in its artifact directory. It first rejects rollback if a
newer service, configuration or frontend deployment exists. It restores the
accepted previous runtime while retaining production run/usage history.

The build and deployment logs under `logs/leto-prod-artifact-*` are private
operational artifacts, not Git input. This runbook records the process;
actual acceptance evidence is appended only after production verification.

## Accepted production state

Production acceptance passed on 2026-10-20. The runtime artifact revision is
`e7245e91186edaa07128dbf382d8c0e5e7a6c13d`; the production deployment helper
revision is `734a14b9d8ed73d273b169e29e39b9430609a03a`. These original objects
remain reachable through `codex/pre-format-20261020` after history formatting.

The accepted code passed Leto 23, Atlas 143, Artemis 678 and Cthulhu 79 tests;
the final deployment helper passed six guard tests. Native PDF/OCR imports,
production SSL and application-role isolation, real model requests under both
caller policies and all 74 published frontend assets passed verification.
An independent check exercised the actual Artemis review adapter and Atlas
query API through Leto. Original Artemis 57 API paths, 91 registered task
codes and 53 scheduler definitions/statuses were retained. PhoenixA, Aegis and
cronjob container identities and start times stayed unchanged.

Production backup: `/home/machine/docker_deploy/leto-release-20261020-134138`.
The private manifest, rollback snapshot, database isolation and real-model
reports are under `logs/leto-prod-artifact-e7245e91186e/` on142. Independent
acceptance is under `logs/leto-release-20261020/`. Production credentials stay
in `/home/machine/data_volume/leto/runtime.env` on72 with mode0600.

The nginx configuration is root-owned. The helper stages its content privately
and uses sudo only to install that named file while preserving ownership.
After an automatically rolled-back first installation, use `--deploy` with
`--resume <rollback-private.json>`; the helper checks stopped artifact containers
and retains the existing production encryption and caller credentials.

Atlas system libraries use the HTTPS USTC mirror listed in the
[Debian mirror directory](https://www.debian.org/mirror/list), with normal signed
repository verification and bounded retries. Application requirements remain
offline and pinned. Superseded temporary build copies were removed; the sealed
production package, manifests, test logs and private rollback evidence remain.
