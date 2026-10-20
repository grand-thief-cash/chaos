# Leto administration in Cthulhu

Leto0.1.2 removes its standalone web assets and administrator-token requirement.
Cthulhu0.53.0 owns the entire `/leto` view: runs, filters, attempt details,
cancellation confirmation, model/caller capacity and the 24-hour usage ledger.
No login or additional tab is involved. Model execution under `/v1/runs` still
requires the existing caller tokens; provider keys and decrypted business
payloads remain absent from management responses.

Both development and production use `/leto-runtime/` as an API prefix.
The Angular development server uses `proxy.conf.cjs` to forward to local8088;
production retains the existing nginx runtime proxy. `/leto-runtime/` itself
and the former `/assets/app.js` return404. Open the Cthulhu route `/leto`.

## Scoped release

Commit Leto and its deployment changes together, with its own version/CHANGELOG;
commit Cthulhu and its version/CHANGELOG separately. Commit messages contain no
blank lines between the version and four-space-indented change bullets.

On142, run with the existing repository venv:

```sh
venv/bin/python deploy/scripts/release_leto_ui.py --build HEAD
venv/bin/python deploy/scripts/release_leto_ui.py --deploy logs/leto-ui-artifact-<revision>/manifest.json
```

The build tests an immutable Git archive (including real dev PostgreSQL tests
and loopback Chromium component tests), builds production Cthulhu, and seals
package/file hashes. It uses installed frontend dependencies and the accepted
production Leto image as the runtime base; no dependencies are downloaded.
`CHAOS_DEPLOY_PASSWORD` is supplied privately through the environment.

The deploy script verifies the accepted0.1.1 runtime and compose metadata,
builds0.1.2 on the existing image ID, waits for queued/running work to drain,
and replaces only the `leto` compose service. It removes the obsolete admin
token from the runtime environment without rotating payload, caller or provider
credentials. It checks unauthenticated management, authenticated execution,
actual synthetic model requests for both callers, and each frontend asset.
It retains old hashed chunks for already-open tabs. Atlas, Artemis, PhoenixA,
Aegis, cronjob and nginx container IDs/start times must remain unchanged.

Any failure after switching restores the prior runtime environment/compose and
frontend. Private baseline, manifest, model results and rollback evidence stay
in the artifact/deployment directories. For an accepted release:

```sh
venv/bin/python deploy/scripts/release_leto_ui.py --rollback logs/leto-ui-artifact-<revision>/rollback-private.json
```

Manual rollback rejects a different runtime image revision, frontend identity
or modified private environment. It drains active work before restoring the
previous service and UI; database/history are retained. No database migration
or caller service restart is part of this release.
