# US risk production release — 2026-10-18

- Application commit: `358487d125bbbe9d087bb8aebbf594619ba8b4c7`; deployment workflow commit: `a7247b21d2210991a3d51f854cd4e2f92d855a8b`.
- Application host:72. PostgreSQL/Redis host:35; `security_prod` only. Development remains142/`security_dev`.
- Versions: PhoenixA1.51.0, Artemis0.67.0, Aegis0.11.0, Cthulhu0.48.0.
- UI: http://192.168.31.72:8083/workbench/risk/macro . Aegis8087, PhoenixA8085, Artemis8084.
- Redis: PhoenixA dev/prod0/1; Artemis2/3. Verify actual commands/cache, not only configuration.

## Artifact and validation

Clean committed application tree `14c8c96ca43aa9afc4302e39471637c31eb7af51`. Package SHA256 `d278bdc83516ea546b8ce1765bf068babff4f008ec5a5ef2cd1e377aa11b830a`; frontend index SHA256 `75d03aed40f478f85709aad7c2aa6334fb402907c0591d7f7e3bd2d5c91882aa`. No49 unrelated staged changes were included.

Aegis198 tests, Artemis83 related tests, full Go regressions, clean production frontend build; existing28 real Chromium tests cover the unchanged frontend code. Same artifact passed seven142 resident checks before promotion.19 independent production checks pass, including direct running-code hashes, assets served via nginx8083, independent database/Redis state and automatic quote collection.

## Data and schedules

Migrations0020–0023 were applied transactionally after a fresh source-registry/migration audit. Bootstrap reuses15,215 actual retained daily observations; current facts and actual CPI captures preserve collection/receipt clocks. No synthetic live record or historical notification was introduced. Independent verification saw15,426 observations and3 bootstrap states.

Production jobs59–63: quotes30s; curve hourly at:07; CPI calendar every6h at:11; CPI window15s (no source request outside the window); recent daily history hourly at:17. Each was triggered through Cronjob and successfully called back before enabling. Subsequent automatic quotes also succeeded. Publisher delay remains distinct from scheduling frequency.

## Recovery records

Remote backup directory: `/home/machine/docker_deploy/us-risk-20261018-181433`.
Old Aegis container: `aegis-backup-us-risk-20261018-181433` (stopped).
Old frontend directory: `/home/machine/data_volume/nginx/html/browser.backup-us-risk-20261018-181433`.

The upgrade workflow preserves original Compose files, task configuration, container inspect data and prior enabled task IDs. Failed upgrades restore the original service/frontend definitions and disable newly created collectors. Additive raw journals and legitimate new facts remain in PostgreSQL; never flush Redis or delete valid facts to roll back the app.

Runtime evidence on142: logs/macro-r37-daily/production/deployment.json and independent-verification.json; initial migration snapshot alongside them; full build logs/macro-r37-release-build-20261018.log. Private configuration/container backups are restricted and excluded from Git. Do not reuse the older first-install script to recreate the existing Aegis container.

## Remaining research and sources

Current daily/intraday/CPI features are observational alerts with frozen rules, not a validated loss probability or automatic position policy. OriginalR29 effectiveness failures remain. FT2/10Y adapter, a credible current DXY feed, broader macro-fact delivery and real-market latency/notification-burden/effectiveness work remain open.
