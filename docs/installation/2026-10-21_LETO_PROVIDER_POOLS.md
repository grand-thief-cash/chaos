# Leto provider pools and Cthulhu sidebar

Release: Leto0.2.0, Cthulhu0.54.0. No caller binary or database migration changes.

## UI and configuration

The existing Cthulhu sidebar exposes `/leto/runs`, `/leto/providers`,
`/leto/models` and `/leto/usage`; `/leto` redirects to runs. Administration
requires no separate login. Provider management supports multiple keys,
rotation/enabling, per-key limits, models, caller permissions and optional
model-specific key subsets. New keys join models using the full provider pool.

Keys are not stored in PostgreSQL. The private catalog lives in
`catalog/providers.yaml` beside the runtime config, or at `LETO_CATALOG_FILE`.
Development: `/home/machine/.local/share/leto/catalog/providers.yaml`.
Production: `/home/machine/data_volume/leto/catalog/providers.yaml`, mounted
writable at `/run/leto/catalog`. The production directory is owned by UID10001
with0700 permissions; files and previous-valid backup use0600. The base runtime
config and container root remain read-only. Never copy this catalog into Git,
frontend assets or public release reports.

Before the first save, existing environment key references and model settings
are imported without creating a file. Existing secrets are never returned;
blank key inputs retain the current reference/value. Newly entered or rotated
keys stay in the private YAML file. Stable key IDs preserve quota accounting.

Saving validates the whole catalog, rejects duplicate keys/aliases and stale
revisions, retains business aliases/caller permissions, writes atomically and
activates in the same runtime process. QUEUED/RUNNING work returns409; retry
after it completes. Provider credit/authentication failures and rate limits
cool down the individual key, allowing other keys to execute. Existing database
attempt counters continue to enforce shared concurrency, rate and token limits.

Manual file changes require a valid0600 file. Reload the page and apply the
pending revision, or restart only Leto. An invalid file fails startup without
echoing its contents. Restore the previous-valid private YAML with the same
ownership/permissions when recovering an invalid manual edit.

## Build, deploy and rollback

Use `deploy/scripts/release_leto_ui.py --build HEAD`, then `--deploy <manifest>`
on142. The script expects production Leto0.1.2, builds on its inspected local
image with pulls/network disabled, and updates only Leto and Cthulhu assets.
Provider/caller keys, payload encryption, base config, tasks and other services
are preserved. The only new writable mount is the catalog directory. Its
one-time ownership setup uses sudo solely for that named empty directory.

Deployment verifies a same-configuration save, file permissions and recovery in
a separate process, then exercises real synthetic calls under both caller
policies. New frontend assets are hashed and older chunks remain for open tabs.
Atlas, Artemis, PhoenixA, Aegis, cronjob and nginx container identities and start
times must remain unchanged. Private baseline, manifest and rollback evidence
remain outside Git.

Artifacts and rollback/test evidence are retained under
`~/.local/share/leto/artifacts/`, outside disposable repository logs. Use the
manifest path printed by the build. The production backup remains under the
named `/home/machine/docker_deploy/leto-ui-*` directory on72.

`--rollback <rollback-private.json>` also rejects a provider revision changed
since deployment; it cannot silently discard configuration edited in the UI.
Automatic failed-promotion recovery restores the prior service/UI and leaves
the private catalog/history available for diagnosis.

Component tests use pinned `@sparticuz/chromium@123.0.1` under
`~/.local/share/chaos-test-tools/chromium`, extracted into its private tmp folder.
The build verifies the package version and regenerates missing executable files;
tooling no longer depends on disposable repository logs. Prepare that package
with npm when setting up a new build host; release builds download no packages.
