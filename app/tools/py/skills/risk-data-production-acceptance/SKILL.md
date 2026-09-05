---
name: risk-data-production-acceptance
description: Validate production risk-data completeness, freshness, quality, and MinIO consistency for the chaos risk platform while reporting scheduler state as non-blocking operational context. Use when deciding whether Phase 0 data is ready for risk business-layer work, rechecking production after downloads or fixes, or producing a repeatable acceptance report for A-share, industry, global market, stress, financial, macro, and research-report datasets.
---

# Risk Data Production Acceptance

Run the production acceptance as a read-only audit and report the result before proposing any data repair or business-layer rollout.

## Required workflow

1. Read [the acceptance contract](references/acceptance_contract.md) and [the production topology](references/production_topology.md).
2. Confirm SSH authentication is available through an SSH agent or `SSH_ASKPASS`. Never put a password in this package, a command-line argument, a report, or version control.
3. Run:

   ```text
   python app/tools/py/skills/risk-data-production-acceptance/scripts/validate_risk_data.py
   ```

4. Open the generated Markdown report. Also retain the JSON snapshot when exact evidence or later comparison is needed.
5. Treat exit code `2` as “audit completed and at least one hard gate failed,” not as a script failure. Exit code `1` means collection or report generation itself failed.
6. Summarize current evidence, distinguish `INFO`, `PASS`, `WARN`, and `FAIL`, and state whether Phase 1 may begin.

## Safety boundary

- Only perform `SELECT`, read-only HTTP GETs, `docker inspect`, and a read-only MinIO `mc du`.
- Do not enable or disable Cronjob tasks, trigger downloads, update rows, delete anomalies, edit production configuration, restart containers, or deploy code as part of this skill.
- If a gate fails, identify the smallest remediation, but wait for a separate user request before changing production.
- Do not print or persist the PostgreSQL password read from the PhoenixA production configuration.
- Preserve source facts. Do not silently reinterpret missing, zero, or malformed values as valid data.

## Interpretation rules

- Judge freshness against the latest plausible trading or publication day, allowing weekends and market holidays. A Thursday or Friday market watermark observed on Saturday is current.
- A successful task run is supporting evidence only. Dataset rows, symbol coverage, watermarks, and quality constraints determine acceptance.
- Task existence, enablement, and recent run status are operational observations only. They do not affect whether already-landed data is sufficient.
- Judge backfill completion from table coverage, watermarks, and quality rather than task status.
- Upstream limitations may be `WARN` only when a documented replacement or degraded path is usable. An unpopulated replacement is not a waiver.
- Eight current A-share core indices may pass freshness when all are near the current market date. Short history is reported separately and does not override the user-approved freshness rule.
- Phase 1 is allowed only when no hard gate is `FAIL`. Warnings must be listed with an owner or accepted exception.

## Output

The command writes timestamped files under `.codex-tmp/risk-data-acceptance` by default:

- `risk-data-acceptance-<timestamp>.md`: concise human acceptance report.
- `risk-data-acceptance-<timestamp>.json`: complete machine-readable snapshot, checks, task states, run history, and raw metrics.

Use `--help` for topology overrides, deterministic `--as-of-date`, offline replay, or output-path options.
