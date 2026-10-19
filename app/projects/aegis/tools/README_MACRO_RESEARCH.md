# US macro risk research

Run these tools on 142 from `/home/machine/projects/chaos`. Historical experiments use HTTP GET and local files; they never write business observations, snapshots, alerts, Redis, or production configuration. The separate persistence verifier below writes only a fresh private workspace test database and stops it afterwards.

The 2026-10-17 report is `docs/research/2026-10-17_US_MACRO_RISK_HISTORICAL_VALIDATION.md`. It contains the source review, data coverage, unsuccessful candidates, and the distinction between shock monitoring and forecasting market losses.

## Reproduce the frozen run

The existing root `venv` supplies the research packages. A separate development environment can install `tools/requirements-macro-research.txt`; production Aegis does not need these dependencies.

```sh
cd /home/machine/projects/chaos
venv/bin/python app/projects/aegis/tools/fetch_us_macro_history.py \
  --cache logs/macro-research-20261017 --end 2026-10-16 \
  --phoenixa-url http://192.168.31.72:8085 --spx-id 13862 --dxy-id 13863 --with-cpi
venv/bin/python app/projects/aegis/tools/evaluate_us_macro_signals.py \
  --cache logs/macro-research-20261017 --output logs/macro-research-results-20261017
venv/bin/python app/projects/aegis/tools/evaluate_us_cpi_events.py \
  --cache logs/macro-research-20261017 --output logs/macro-research-results-20261017
venv/bin/python app/projects/aegis/tools/validate_us_macro_robustness.py \
  --cache logs/macro-research-20261017 --output logs/macro-research-results-20261017
venv/bin/python app/projects/aegis/tools/compare_us_macro_models.py \
  --cache logs/macro-research-20261017 --output logs/macro-research-results-20261017
PYTHONPATH=app/projects/aegis venv/bin/python -m pytest -q app/projects/aegis/tests
```

The downloader reuses cached files. Use a new cache directory for a new experiment. `--refresh` explicitly replaces the local cache. Security IDs are resolved from the current registry; 13862 and 13863 identify the verified global SPX and DXY indices in this run. Symbol UDI also identifies an unrelated US fund, so do not resolve by symbol alone.

`--with-cpi` obtains the public client headers from the installed AKShare adapter. That optional dependency is already present in the Artemis development environment. The downloader uses bounded, resumable requests rather than the SDK's unbounded history loop. The historical publisher API currently stops at 2025-08-12 for complete actual/forecast observations. It is not the production latest-release provider.

## Input contract

Each daily/monthly JSON file has `series`, source provenance and `rows: [{date: "YYYY-MM-DD", value: number}]`. Files are named `SP500`, `SPX`, `NASDAQ100`, `DGS2`, `DGS10`, `DGS30`, `DCOILBRENTEU`, `DXY`, `CPIAUCSL`, `CPILFESL`, `CPIAUCNS`, `CPILFENS` followed by `.json`. CPI event files are `CPI_RELEASE_HISTORY.json` and `CORE_CPI_RELEASE_HISTORY.json`, with `rows: [{date, actual, forecast, previous}]`. Event dates are publication dates; the monthly index dates are reference months.

Primary daily evaluation reads SP500, SPX, NASDAQ100, DGS2, DGS10, DGS30, DCOILBRENTEU and DXY. CPI index files support the documented data audit; event analysis uses the separate release files. No macro feature receives a value from a future observation. Historical FRED values are latest vintage; conservative publication lags do not convert them into a fully recovered point-in-time archive.

`specification.json` records the fixed grid, splits, source discrepancies, availability assumptions and SHA256 of every cached input. `results.json` retains all candidate results; the other three outputs contain CPI events, annual robustness and model ablations. The committed `docs/research/2026-10-17_macro_risk/metrics.json` contains the complete derived result bundle. Raw copyrighted index histories remain in the ignored research cache.

## Interpretation

- Association uses same-date changes; predictive tests use delayed availability and subsequent equity returns.
- Rates use basis-point differences; Brent and DXY use percent changes. The change is computed within the source's own observation sequence.
- Calendar alignment carries a value for at most three calendar days, then applies the declared publication delay. Sensitivity results change those delays explicitly.
- The primary target is a minimum close-to-signal-close return of -3% or worse over the following five equity sessions. The final five labels of every train/test segment are purged.
- Consecutive alert days overlap. Episode output applies a five-session cooldown, and block intervals preserve 20-session temporal dependence. Very sparse samples do not receive a misleading all-zero bootstrap interval.
- Candidate selection uses training only. Supplementary model comparisons were devised after initial results and are exploratory robustness checks; they are not another pristine holdout.
- The model comparison includes a historical-frequency forecast, price-only baseline, macro additions and an extra-30Y ablation on identical dates. Fixed ridge logistic models fit standardization and 95th-percentile score thresholds on training data only. This score budget is an experiment, not a production admission rule.

The research output does not enable new production alert thresholds or advertise an estimated crash probability.


## Research figures

`plot_us_macro_results.py` uses ReportLab's chart library to generate standalone SVG figures from the committed derived metrics. This optional step can run in a local document runtime with ReportLab installed:

```sh
python app/projects/aegis/tools/plot_us_macro_results.py \
  --metrics docs/research/2026-10-17_macro_risk/metrics.json \
  --output docs/research/2026-10-17_macro_risk
```

The committed PNG previews were rasterized from those SVGs with the bundled Sharp renderer and visually checked. No service screenshot or production-page visual acceptance is claimed by these figures.

## 2026-10-18 market-risk experiment loop

Read `docs/research/2026-10-18_US_MARKET_RISK_EXPERIMENTS.md` and the dated Nasdaq ledger before interpreting results. R1/R2/R5/R6/R7 failed at least one declared criterion. R3 established an asset-tail-calibration improvement; R8 originally crossed point-estimate matching goals by one extra event. R9/R10 withdrew that interpretation after finding an earlier baseline warning outside the matching window; use lifecycle audit results. R11 price-recovery exits remain too persistent. No research probabilities or thresholds are enabled in production.

Use a new cache and output directories to preserve each frozen run:

```sh
venv/bin/python app/projects/aegis/tools/fetch_market_research_extensions.py --base-cache logs/macro-research-20261017 --cache logs/macro-market-research-20261018 --with-vxn
venv/bin/python app/projects/aegis/tools/experiment_market_transmission.py --cache logs/macro-market-research-20261018 --output logs/macro-market-r1-20261018
venv/bin/python app/projects/aegis/tools/experiment_risk_budget.py --cache logs/macro-market-research-20261018 --output logs/macro-market-r2-verified-20261018
venv/bin/python app/projects/aegis/tools/experiment_tail_risk.py --cache logs/macro-market-research-20261018 --output logs/macro-market-r3-20261018
venv/bin/python app/projects/aegis/tools/validate_tail_risk.py --cache logs/macro-market-research-20261018 --r1 logs/macro-market-r1-20261018 --r3 logs/macro-market-r3-20261018 --output logs/macro-market-r4-verified-20261018
venv/bin/python app/projects/aegis/tools/experiment_pressure_states.py --cache logs/macro-market-research-20261018 --output logs/macro-market-r5-20261018
venv/bin/python app/projects/aegis/tools/experiment_train_selected_pressure.py --cache logs/macro-market-research-20261018 --output logs/macro-market-r6-20261018
venv/bin/python app/projects/aegis/tools/experiment_cumulative_pressure.py --cache logs/macro-market-research-20261018 --output logs/macro-market-r7-20261018
venv/bin/python app/projects/aegis/tools/experiment_native_implied_risk.py --cache logs/macro-market-research-20261018 --output logs/macro-market-r8-20261018
PYTHONPATH=app/projects/aegis venv/bin/python -m pytest -q app/projects/aegis/tests
```

All tools are offline or bounded HTTP GET collectors. They never create trades, production alerts, observations, Redis writes or database migrations. Source histories may change on a new download; recorded input hashes identify the actual frozen data. Yahoo returned 429 and Eastmoney intraday requests disconnected in this run; these are retained failures, not reasons to relabel daily results as intraday evidence.

### Pressure-state evaluation audit

```sh
venv/bin/python app/projects/aegis/tools/validate_pressure_candidate.py --cache logs/macro-market-research-20261018 --r7 logs/macro-market-r7-20261018 --r8 logs/macro-market-r8-20261018 --output logs/macro-market-r9-20261018
venv/bin/python app/projects/aegis/tools/audit_pressure_state_lifecycle.py --cache logs/macro-market-research-20261018 --output logs/macro-market-r10-20261018
venv/bin/python app/projects/aegis/tools/experiment_price_recovery.py --cache logs/macro-market-research-20261018 --output logs/macro-market-r11-20261018
```

A prior raw warning, a real notification, an active state at deeper drawdown, and uninterrupted early awareness are different outputs. Do not substitute one for another or promote a gain caused by the arbitrary pre-breach matching boundary. The March 2026 timeline and every earlier result are retained in the derived metrics bundle.

### Credit mechanisms and CPI event timing

```sh
venv/bin/python app/projects/aegis/tools/fetch_market_research_extensions.py --base-cache logs/macro-market-research-20261018 --cache logs/macro-mechanisms-research-20261018 --with-vxn --with-mechanisms --with-cpi-archive
venv/bin/python app/projects/aegis/tools/experiment_credit_real_rates.py --cache logs/macro-mechanisms-research-20261018 --output logs/macro-market-r12-20261018
venv/bin/python app/projects/aegis/tools/experiment_cpi_event_timing.py --cache logs/macro-mechanisms-research-20261018 --nowcast logs/macro-event-sources-20261018/nowcast_month.json --output logs/macro-market-r13-20261018
venv/bin/python app/projects/aegis/tools/experiment_cpi_calendar_risk.py --cache logs/macro-mechanisms-research-20261018 --nowcast logs/macro-event-sources-20261018/nowcast_month.json --output logs/macro-market-r14-20261018
PYTHONPATH=app/projects/aegis venv/bin/python -m pytest app/projects/aegis/tests -q
```

The fetch option writes the new archive to `logs/macro-mechanisms-research-20261018/nowcast_month.json`; the commands above retain the actual frozen initial POC path. For a fresh run use the new cache path for `--nowcast`. Do not overwrite frozen experiment output directories; choose a new output path and compare hashes. Re-downloaded vendor histories can revise.

BAA10Y is a seasoned Baa-minus-Treasury spread, not OAS or EBP. DFII10 may be negative. T10YIE is inflation compensation, not a pure CPI forecast. R12 delays new daily mechanisms two equity sessions and purges each horizon at yearly boundaries.

The Cleveland Fed archive contains **model** MoM forecasts and first actuals, not survey consensus. Parse chart year rollovers and vertical annotation lines; exclude absent actuals and all release-day forecast updates. Keep initial actual zero valid. R13 separates announcement-day returns, returns including that day, and future returns after the same close. An association including the announcement cannot be counted as an advance prediction from that close. Annual training labels crossing the year are purged.

R14 uses only the release calendar and earlier returns, never the CPI outcome; the historical release dates are not a complete archive of advance calendar vintages. All three new experiments failed their declared incremental-success criteria. Research remains active; no live thresholds or probability outputs were changed.

### Intraday source-clock audit and CPI replay

```sh
venv/bin/python app/projects/aegis/tools/fetch_histdata_research.py --cache logs/macro-histdata-research-20261018 --symbols SPXUSD NSXUSD BCOUSD --periods 2022 2026-07 2026-09 2026-10
venv/bin/python app/projects/aegis/tools/audit_intraday_source_clock.py --cache logs/macro-histdata-research-20261018 --daily logs/macro-mechanisms-research-20261018 --output logs/macro-market-r16-verified-20261018
venv/bin/python app/projects/aegis/tools/experiment_intraday_cpi_replay.py --cache logs/macro-histdata-research-20261018 --daily logs/macro-mechanisms-research-20261018 --nowcast logs/macro-event-sources-20261018/nowcast_month.json --clock EU_DST_OFFSET --round-id R17 --output logs/macro-market-r17-20261018
```

Use a **new output directory** for reruns. The downloader uses the site's public file-download form (a read-only download via POST), validates the requested symbol/period and never submits unrelated forms. Current-year files are monthly; older public files are annual. Cache existing archives and preserve input hashes. The partial October capture ends October9, not October14.

The site's documented fixedEST clock was contradicted by actual source data. R16 compares documentedEST/NewYork/EuropeanDST clocks on common official close dates, retains ties, and records an additional independently dated FOMC anchor during US/EU DST mismatch. The European transition mapping is used only for the audited capture. **Require explicit --clock**; don't apply the vendorFAQ blindly or choose a clock by better alert scores. R15 documented-clock outputs remain for audit and are not valid early-warning evidence.

Provider SPXUSD/NSXUSD/BCOUSD are separate instruments from official cash indexes and exchange futures. Identical duplicate rows are deduplicated; conflicting unversioned minute values are excluded with timestamps retained. Never fill future prices backward. Triggers use completed minute closes; add evaluation and source delay before measuring remaining losses. A same-window deep move is not automatically a move after notification. Most CPI first jumps preceded a minute-based notification in this POC; no production threshold promotion follows.

Cboe delayed-quote POCs were discontinued after finding the quote-table page's automated-extraction prohibition. Do not turn those test URLs into an automatic production collector. This does not remove the separately published historical dailyCSV research source. Other failed/partial source responses remain in the research logs. No service deployment or business-database write was performed.

### Pre-CPI protection and public US quotes

```sh
venv/bin/python app/projects/aegis/tools/fetch_histdata_research.py --cache logs/macro-histdata-research-r18-20261018 --symbols SPXUSD NSXUSD --periods 2023 2024 2025
venv/bin/python app/projects/aegis/tools/experiment_pre_cpi_uncertainty.py --old-cache logs/macro-histdata-research-20261018 --new-cache logs/macro-histdata-research-r18-20261018 --daily logs/macro-mechanisms-research-20261018 --nowcast logs/macro-event-sources-20261018/nowcast_month.json --registration docs/research/2026-10-18_market_experiments/r18_preregister.json --output logs/macro-market-r18-new-run
venv/bin/python app/projects/aegis/tools/public_risk_market_poc.py --cache logs/public-us-new-capture --fetch --expected-session 2026-10-16 --output logs/public-us-new-result
venv/bin/python app/projects/aegis/tools/experiment_pre_cpi_protection.py --r18 logs/macro-market-r18-20261018 --old-cache logs/macro-histdata-research-20261018 --new-cache logs/macro-histdata-research-r18-20261018 --registration docs/research/2026-10-18_market_experiments/r20_preregister.json --output logs/macro-market-r20-new-run
venv/bin/python app/projects/aegis/tools/experiment_equal_weight_divergence.py --cache logs/macro-mechanisms-research-20261018 --equal-cache logs/macro-equal-weight-research-20261018 --fetch --registration docs/research/2026-10-18_market_experiments/r21_preregister.json --output logs/macro-market-r21-new-run
```

Use new capture/output directories and the actual expected cash session. The quote POC uses public Tencent snapshots plus Eastmoney recent ETF cash-session history. Retain partial successes; a failed minute request must not erase an independent valid quote. Source and reception timestamps stay separate. Tencent stale VIX is not a current observation. Eastmoney f58 matched a session average, not the last traded price; use close. Previous-close metadata applies only to its corresponding latest session. Repeated weekend responses do not establish intraday delay or premarket coverage.

R18 forecast-error uncertainty is not the investor-attention measure in the cited paper. R20 keeps losses, opportunity costs, exposure controls and both transaction legs; an oracle exposure match is diagnostic only. Source-window exclusions are inherited and listed, so conditional event returns cannot be reported as a full portfolio CAGR. R21 uses Nasdaq equal/cap PRICE indexes with a one-session lag; it is not actual constituent breadth. Keep all failed tests and do not promote any component merely because one point estimate improves.

Dukascopy was explicitly blocked by company browser policy, so no raw HTTP, proxy, alternate browser or host workaround is permitted. Stooq presented browser verification and was not used as a raw-download workaround. Cboe quote-table automation remains discontinued. These do not prevent research using separately accessible, independent public sources.

### Short-tenor event calibration and notification bundles

```sh
venv/bin/python app/projects/aegis/tools/experiment_short_implied_event_risk.py --r18 logs/macro-market-r18-20261018 --daily logs/macro-mechanisms-research-20261018 --implied logs/new-vix9d-capture --fetch --registration docs/research/2026-10-18_market_experiments/r22_preregister.json --output logs/new-r22-result
venv/bin/python app/projects/aegis/tools/fetch_histdata_research.py --cache logs/macro-histdata-research-r23-20261018 --symbols SPXUSD NSXUSD --periods 2018 2019 2020 2021
venv/bin/python app/projects/aegis/tools/audit_histdata_year_clocks.py --cache logs/macro-histdata-research-r23-20261018 --daily logs/macro-mechanisms-research-20261018 --output logs/new-year-clock-audit
venv/bin/python app/projects/aegis/tools/validate_cpi_implied_regimes.py --new-cache logs/macro-histdata-research-r23-20261018 --old-cache logs/macro-histdata-research-20261018 --recent-cache logs/macro-histdata-research-r18-20261018 --daily logs/macro-mechanisms-research-20261018 --implied logs/macro-short-implied-research-20261018 --nowcast logs/macro-event-sources-20261018/nowcast_month.json --registration docs/research/2026-10-18_market_experiments/r23_preregister.json --clock-map docs/research/2026-10-18_market_experiments/r23_clock_amendment.json --output logs/new-r23-verified-result
venv/bin/python app/projects/aegis/tools/audit_notification_bundles.py --cache logs/macro-mechanisms-research-20261018 --registration docs/research/2026-10-18_market_experiments/r24_preregister.json --output logs/new-notification-audit
```

Use new output directories. VIX9D comes only from the daily CSV explicitly linked on Cboe's historical page; source quotes/chart extraction remains discontinued. A nine-calendar-day implied variance is not the event premium isolated in the cited papers or a physical loss probability. R22's recent-sample gains did not survive R23's expanded-regime test.

R23's initial all-yearEU clock was contradicted for2018 by official close alignment and dated policy announcements. The amendment fixes2018 toNewYork and retains2019+EU transition mapping for these exact captures. It is bound to ZIP hashes; new source bytes need another clock check. All original model forms, test years and criteria remain unchanged. Keep original output as withdrawn timing interpretation rather than overwriting it.

Notification bundling conserves complete payloads, including nested evidence snapshots. Only events from the same evaluation can be bundled. No actual notifications are sent by the research tool, and fewer messages do not mean fewer false forecasts or better market coverage.

Optional figure reproduction uses Matplotlib3.10.7 installed into a separate research directory, leaving application dependencies unchanged:

```sh
venv/bin/python -m pip install --no-cache-dir --target logs/macro-research-plot-libs matplotlib==3.10.7
PYTHONPATH=logs/macro-research-plot-libs MPLCONFIGDIR=logs/macro-mpl-cache venv/bin/python app/projects/aegis/tools/plot_cpi_implied_validation.py --forecasts logs/macro-market-r23-verified-20261018/forecasts.csv --nowcast logs/macro-event-sources-20261018/nowcast_month.json --output docs/research/2026-10-18_market_experiments/cpi_event_calibration.png
```

### CPI release capture and daily lifecycle upgrades

```sh
venv/bin/python app/projects/aegis/tools/fetch_cpi_calendar_research.py --dates 2026-11-10 --output logs/new-calendar-capture
venv/bin/python app/projects/aegis/tools/validate_cpi_release_sources.py --root . --output logs/new-r25-validation
venv/bin/python app/projects/aegis/tools/validate_pressure_upgrades.py --cache logs/macro-mechanisms-research-20261018 --registration docs/research/2026-10-18_market_experiments/r26_preregister.json --output logs/new-r26-validation
PYTHONPATH=app/projects/aegis venv/bin/python -m pytest app/projects/aegis/tests -q
```

The R25 validator reproduces fixed2026-10-18 captures already retained in the documented142 logs directories; it does not download or certify new releases. The standalone fetcher explicitly captures requested dates using plain requests, page numbers and hasMore/total; repeated pages and401/403/429 stop. No browser fingerprint/cookie challenge emulation is used. Do not retry BLS142403 or use the stale Jin10 report endpoint as a current feed. ForexFactory's publisher-linked export has forecasts but no actual/reference month; cache hourly.

R25's original five-date historical-coverage requirement failed. Current four facts matchBLS; consensus captured after release cannot be backdated. The release journal keeps first receipt, revisions/reversions, zero/negative percentages and strict as-of access. Research output only; existing positive-index observation API is not repurposed.

R26 preservesR11 entries/half-recovery and restores once-only acute-loss upgrades at twice the existing daily floor. It is an implementation/transport check on reused history, not an independent holdout or improved crash forecast. Pressure/repair phases do not remove active days from the original failed35% criterion. Recovery advances only finalized cash sessions; repeated identical sessions are idempotent, changed history needs explicit replay. OPEN/UPGRADE push burden excludesRESOLVE, which remains a separately counted status event. No real messages are sent.

### Sequential CPI calibration and captured-source composition

```sh
venv/bin/python app/projects/aegis/tools/experiment_online_cpi_calibration.py --r23 logs/macro-market-r23-verified-20261018 --registration docs/research/2026-10-18_market_experiments/r27_preregister.json --output logs/new-r27-calibration
venv/bin/python app/projects/aegis/tools/assemble_us_risk_shadow.py --root . --registration docs/research/2026-10-18_market_experiments/r28_preregister.json --output logs/new-r28-composition
PYTHONPATH=logs/macro-research-plot-libs MPLCONFIGDIR=logs/macro-mpl-cache venv/bin/python app/projects/aegis/tools/plot_online_cpi_calibration.py --results logs/new-r27-calibration/results.json --output logs/new-r27-figure.png
```

R27 reuses the correctedR23 captured windows, matches every annual baseline row, and updates only after completed events. Bootstrap block units are CPI events, not cash sessions. ACI's fixed.005 step comes from the cited primary paper; its daily two-sided GARCH volatility task and long-run guarantee are not replicated by this one-sided65-event application. Rank beyond the finite calibration sample uses a separately counted natural-100% bound. Initial2019 prequential projections seed prior exposure controls; ACI restarts at2020 as registered. All trades share the original complete dates and explicit costs; oracle mean exposure is non-executable. Failed criteria remain.

R28 reads the retained142 caches listed in its input hashes, with no network/DB/push writes. Output overview.json preserves current quote vs daily-state dates, source receipts, CPI published vs archived-prior consensus, daily yield bp vs oil pct, and SOXX ETF vs SOX cash index. Missing/oldDXY does not suppress available stock pressure; passing composition is not full source coverage or live latency. Macro facts are captured with ordinary requests from already-used Eastmoney curve/Brent endpoints; raw capture scripts and all rejected-source evidence remain142 logs. Never retryTE/WSCN403 or CNBC restricted surfaces through alternate endpoints. Moreira/Muir-style daily volatility evidence remains a separate task from failed CPI bands.

### Fixed-alpha ablation and isolated persistence verification (R29/R30)

```sh
venv/bin/python app/projects/aegis/tools/experiment_cpi_rank_ablation.py --r23 logs/macro-market-r23-verified-20261018 --r27 logs/macro-market-r27-verified-20261018 --registration docs/research/2026-10-18_market_experiments/r29_preregister.json --output logs/new-r29-ablation
venv/bin/python app/projects/aegis/tools/verify_macro_release_persistence.py --root . --runtime logs/macro-pg14-runtime-20261018/runtime --output logs/new-release-contract
/usr/local/go/bin/go -C app/projects/phoenixA test ./...
PYTHONPATH=app/projects/aegis venv/bin/python -m pytest app/projects/aegis/tests -q
```

R29 preserves each original R27 ACI path/weight and the same65 events. Fixed alpha uses the identical finite-sample rank estimator. Oracle constant exposure is recalculated inside every bootstrap resample; conditional resampling of frozen forecasts does not cover model-estimation/unseen-regime uncertainty. Both preregistered requirements fail; retain full outputs, no adaptive CPI rule promotion.

The persistence verifier requires the existing Python psycopg2/psycopg driver and an already extracted Ubuntu PostgreSQL14 runtime (`postgresql-14` plus matching `libpq5`,14.24 in this run). Packages were obtained with the configured Ubuntu APT repository and extracted rootlessly into `logs/macro-pg14-runtime-20261018/runtime` using `dpkg-deb -x`; no system installation or app dependencies changed. Package SHA256s are in metrics.R30.runtime_packages. `--runtime` and an unused `--output` must resolve below this checkout's logs directory. It starts a private socket, no TCP listener, and creates only macro_release_test_r30. The Go test separately refuses non-test database names or sockets outside workspace logs. No application DSN, credential or existing cluster is used. Output JSON is explicitly synthetic;9 DB subtests exercise real SQL, transactions/concurrency, handlers and stable pagination, then7 Aegis checks consume the actual HTTP JSON. The first missing-libpq environment failure remains in logs; successful final run stops its cluster. No live CPI latency claim or business/production migration follows from this test.

### CPI collector capture and replay (R31)

```sh
# Live ordinary HTTP; do not repeat for offline verification.
venv/bin/python app/projects/aegis/tools/validate_cpi_collector_capture.py --root . --registration docs/research/2026-10-18_market_experiments/r31_collector_specification.json --output logs/new-cpi-capture
venv/bin/python app/projects/aegis/tools/validate_cpi_collector_capture.py --root . --registration docs/research/2026-10-18_market_experiments/r31_collector_specification.json --replay logs/new-cpi-capture --output logs/new-cpi-replay
venv/bin/python app/projects/aegis/tools/verify_macro_release_persistence.py --root . --runtime logs/macro-pg14-runtime-20261018/runtime --capture-fixture logs/new-cpi-capture/capture_fixture.json --output logs/new-cpi-persistence
PYTHONPATH=app/projects/artemis venv/bin/python -m pytest app/projects/artemis/tests/test_cpi_release_sources.py app/projects/artemis/tests/test_macro_sources.py app/projects/artemis/tests/test_config_manager.py -q
```

Initial47-day Baidu query failed with ResultCode-1; retain logs/macro-r31-cpi-live-20261018 and its failed driver log. Amendment discovers dates using the known Eastmoney PUBLISH_DATE hint/weekly calendar, then calls Baidu only for those single days. Midnight is never the release clock. Actual-source captures are labelled separately from synthetic edge cases. Final offline replay covers code changes that preserve cache/backoff across TaskRegistry task-module reloads and report partial metric gaps; it matches the previously captured12 metric/value/schedule contracts without new network requests. It does not assert raw fixture bytes or request/parse timestamps are identical, or measure first-publication latency.

Artemis CPI_RELEASE_REFRESH is registered with calendar/window scopes. Production Cronjob jobs and mounted variant are not enabled here. Publisher permission-stop keys use the existing Artemis Redis namespace with no expiry; operator clearing also requires worker restart to clear memory.429 waits Retry-After or1hour; temporary network errors60seconds. Other facts/publishers remain usable. The shared Redis JSON cache accepts optional expiry; all existing TTL callers keep their prior behavior.

### Runtime US observation/API verification (R32)

```sh
venv/bin/python app/projects/aegis/tools/prepare_us_risk_capture_fixture.py --root . --output logs/new-us-source-fixture
venv/bin/python app/projects/aegis/tools/verify_macro_release_persistence.py --root . --runtime logs/macro-pg14-runtime-20261018/runtime --output logs/new-us-api-db --us-risk-fixture logs/new-us-source-fixture/fixture.json
PYTHONPATH=app/projects/aegis venv/bin/python -m pytest app/projects/aegis/tests -q
PYTHONPATH=app/projects/artemis venv/bin/python -m pytest app/projects/artemis/tests/test_us_risk_sources.py app/projects/artemis/tests/test_cpi_release_sources.py app/projects/artemis/tests/test_macro_sources.py app/projects/artemis/tests/test_config_manager.py -q
/usr/local/go/bin/go -C app/projects/phoenixA test ./...
```

R32 reuses retained Tencent5/Brent1/Treasury12 observations and12 CPI captures; no repeated public feed request. It creates a second dedicated private test database, opens a temporary Go HTTP listener bound only to loopback, posts actual collector payloads, and runs the actual Aegis ASGI route against Go GET/SQL. The listener closes and both databases stop. Synthetic edge cases remain labelled separately from retained actual captures. The snapshot is dated; on later replay, quotes may correctly be older than the current cash session rather than pretending to be current.

Source IDs18/19 were verified unused in production by read-only GET; no business migration or scheduler enablement. New US source tasks preserve each instrument/clock/baseline and allow signed/zero yields. Cboe support is only its separately published daily VIX CSV, never the prohibited automatic quote/chart surface. Calendar rules are checked against officialNYSE2026-2028 and Nasdaq's2025 special closure; futures/Treasury calendars and live latency are not established by this cash-calendar test. Full daily lifecycle/notice runtime, UI, current DXY/intraday-yield source and deployment acceptance remain.

### Restartable daily state and calendar audit

```sh
PYTHONPATH=app/projects/aegis venv/bin/python app/projects/aegis/tools/audit_daily_runtime.py --cache logs/macro-market-research-20261018 --output logs/new-daily-calendar-audit
venv/bin/python app/projects/aegis/tools/verify_macro_release_persistence.py --root . --runtime logs/macro-pg14-runtime-20261018/runtime --output logs/new-daily-private-db --us-risk-fixture logs/macro-r32-source-fixture-20261018/fixture.json
```

Daily audit compares the incremental runtime exactly with R26 raw history, then reports cash-calendar cleanup with frozen thresholds and source/code hashes. No new holdout or refit. The private database runner now also validates six daily transaction subtests,19 actual HTTP lifecycle checks and10 separately labelled retained-history checks over15,215 actual FRED/Cboe observations. It never connects to a business DSN; both private databases and the loopback HTTP listener stop on completion/failure. Synthetic daily price sequences are not real source measurements. Latest successful evidence is logs/macro-r33-http-pg-second-20261018; the earlier first run failed on a test helper GORM primary-key lookup and its private DB was stopped.

The worker checkpoints EWMA, CUSUM, close window and lifecycle with actual source IDs. Initial bootstrap reconstructs present state without retroactive notices, then one completed session commits atomically with its transition. Exact retries/restarts deduplicate; stale concurrent parents409; missing day cannot advance quiet count and real backfill resumes; processed revisions require explicit replay. Recent six close references and previous lagged VIX input are checked on subsequent runs; this is not a full nightly audit of every old provider revision. Quote and other-source facts remain independent. Default worker disabled until migrations/sources/acceptance, then AEGIS_US_DAILY_ENABLED=true enables normal app lifespan handling. No external delivery, real-market first-release latency or production rollout is certified here.

### Read-only charts and US risk frontend validation

The private DB verifier also exercises the actual Aegis series route after retained actual history is stored:17 history/chart checks. Sources, identities, daily precision and signed yield units remain separate. The original18-observation fixture contains Eastmoney Treasury history, not an additional FRED Treasury stream; two-source separation has a separate explicit unit fixture. First R34 private run's incorrect two-source expectation is retained, corrected final run passes with DB stopped.

Frontend commands from app/projects/cthulhu (set CHROME_BIN to a real Chromium/Chrome binary):
```sh
node node_modules/@angular/cli/bin/ng.js test --watch=false --browsers=ChromeHeadlessWorkspace --karma-config karma.us-risk.conf.cjs --include=src/app/features/workbench/pages/us-market-risk.panel.spec.ts --include=src/app/features/workbench/services/us-risk-api.service.spec.ts --include=src/app/features/workbench/services/risk-intelligence-api.service.spec.ts
node node_modules/@angular/cli/bin/ng.js build --configuration production
```
Actual15-test evidence uses packaged Chromium123.0.6312.0 on142, against local fixture/API mocks only. No company-blocked browser/application/publisher was accessed. Earlier jsdom launcher connected but could not execute the Angular module bundle and timed out; it is not counted as passed. Google headless-shell download was slow and intentionally stopped after the packaged Chromium executed real tests; a redundant extraction/version diagnostic was also stopped. Metadata and process cleanup are in logs/macro-ui-chromium-runtime and logs/macro-r34-browser-setup-stop.json. Visual screenshots use a separate loopback static fixture and test-only Noto Sans SC fonts; they are not live service acceptance. Production build must use an isolated Git export, excluding unrelated staged work.

### Fact-event persistence and CPI pre-release capture timing

The private runner now creates0023_us_risk_event_notice and runs8 event-specific PostgreSQL subtests plus13 actual HTTP event checks. Database clock fixtures for historical intraday cases are explicitly synthetic; actual event receipt stays real and the live HTTP preparation rejects backdated evaluation. CPI HTTP timing uses a clearly synthetic schedule a few seconds in the future, really archives the forecast before it, waits a few seconds, posts zero actual and a later source update, and tests that late forecasts are rejected as prior. This verifies processing, not real CPI source latency. Thirty DB subtests,18 retained-history/chart checks, original19daily/15USAPI/7CPI plusAegis186 andChromium17 pass. Evidence logs/macro-r35-event-http-pg-final-20261018. No business DSN used, private services stopped.

USFactEventWorker only emits candidates during the verified cash window/first postclose hour, or CPI preparation/new actual/recent source-update timing. Latest source IDs and optional consensus reference are checked server-side; exact event keys and monotonic severity survive restarts. Existing daily active pressure suppresses repeated equal/lower intraday notice; one acute upgrade per active daily episode. Daily recovery unchanged. API/worker defaultdisabled until migrations/sources/configuration acceptance. Current risk page consumes new kinds; cross-route proactive delivery and actual notification workload still pending. No new forecast/holdout claim.

### R38 frozen recovery/downside allocation experiment

Run experiment_recovery_downside_protection.py with --cache, --registration r38_policy_specification.json and --output; never overwrite existing results. The two candidates are registered before execution, with input hashes, exact costs/delays and six joint-market comparisons. Both fail; do not promote or tune on these outputs. Existing price-state/notice rules remain unchanged. Tests cover prefix invariance, negative-return scale, prior-only mean, drift rebalancing, a constant-allocation null and Holm adjustment.206 full Aegis tests pass.

Plot primary_daily_paths.csv using plot_recovery_downside_protection.cjs [output_directory], with the project's installed ECharts SSR SVG runtime. Offline Chromium/CDP rendering is a local research fixture, not a deployed-page check. Matplotlib unavailable and an earlier CLI screenshot timed out; final SVG/PNG rendered and inspected. No new runtime dependency or production action.


### R66 fixed macro-magnitude protection diagnostic

```sh
PYTHONPATH=app/projects/aegis venv/bin/python3.11 -m pytest app/projects/aegis/tests -q
PYTHONPATH=app/projects/aegis venv/bin/python3.11 app/projects/aegis/tools/experiment_macro_alert_protection.py --cache logs/macro-market-research-20261018 --registration docs/research/2026-10-19_R66_MACRO_PROTECTION_SPEC.json --output logs/new-r66-macro-protection
```

The specification and nine input hashes were committed before outcomes. Reuse frozen daily histories; no source request, company sampling or production connection. Existing 10/20bp Treasury, 3/5% Brent and 1/1.5% DXY magnitude bands feed one fixed five-session half-exposure diagnostic, with source availability lag plus next-close execution. Both directions are facts, not a claimed directional stock forecast. Compare buy-and-hold, a strictly prior expanding average allocation and a diagnostic ex-post exposure-matched allocation including rebalancing costs. SPX and NDX are joint primary assets; SOX and the no-oil variant are diagnostic only.

Retain the full cost/delay grid and annual results; use circular joint-calendar blocks with preregistered seeds and primary Holm adjustment. Never select a passing variant after failure. This is newly frozen analysis on already examined data, not an untouched holdout or a replay of live quote receipt. Treasury constant-maturity and Brent spot differ from the production quote instruments; latest vintages, assumed publication delays, the DXY cutoff and approximate cash carry limit interpretation. No worker imports this tool, and no allocation instruction is issued.


### R67 macro receipt and notice eligibility audit

```sh
PYTHONPATH=app/projects/aegis venv/bin/python3.11 app/projects/aegis/tools/audit_macro_notice_inputs.py --capture logs/macro-r67-production-receipts/capture.json --output logs/new-r67-receipt-audit
```

Input is a retained read-only SQL capture with explicit capture/window clocks, observation identities, full source clocks/baselines, cursors and actual notice records. The tool has no network/database client and never writes production. It separates magnitude-qualified observations, first-possible receipt-time clock eligibility, source-date coverage and actual notice counts. First receipt is not actual worker scheduling or a cursor replay; observation counts are not unique alert episodes. Preserve absent clocks, old daily facts and source stalls. Eight tests cover units, negative/zero yields, receipt/source chronology, New York date boundaries, date-only facts, duplicate/future inputs and late arrival of older source records. Latest production snapshot is descriptive and dated; neither no notice nor a short freshness sample certifies absence of risk, permanent coverage or investment profitability.

R67 freezes the former90-minute quote eligibility rule and its dated input capture. After R68, it remains a historical audit, not the current server eligibility contract: same-session delayed source facts are retained with source/receipt clocks. Do not apply the legacy eligibility counts to a new runtime capture without specifying its actual deployed rule.
