Minimal scaffold for internal TaskUnit-based data pulling service.

## Quick start

```bash
pip install -e .[dev]
python run_server.py
```

POST http://localhost:8000/tasks/pull_stock_quotes/run to trigger sample task.
# Artemis (Phase 1)

## Company Quality Financial V1

The read-only `/bi/company-quality` report uses PhoenixA AmazingData statements
directly, without Feature Platform or persisted business scores. The 21-metric
scorecard allocates 30/25/25/20 points to profitability, earnings quality,
growth and financial health. The cache remains Artemis-owned, versioned,
partitioned by runtime/data environment, and rebuildable with a 72-hour TTL.

`pilot_score` is retained as the backward-compatible reference score. A
`company_score` is published only at weighted coverage >=80% with six consecutive
completed annual points, current annual data, positive parent equity and an
industry mapping. The default core watch list requires >=90% coverage; explicit
name/symbol searches include withheld companies. Missing indicators and their
weights/reasons are always returned. Coverage is valid weight /100, not a count
of fields. Contributions include the coverage penalty and sum to the reference
score. Financial scores do not certify audit/governance risk or imply returns.

Unknown debt components and goodwill are never filled with zero. ROIC requires
known opening/closing invested capital. Unverified corporate-action adjustments
keep adjusted EPS CAGR missing, even when raw shares are available. Industry-only
receivable/inventory slopes require at least 15 valid industry peers. Other
metrics can fall back to market peers with reduced confidence; lower-is-better
metrics reverse ranks. Winsor boundaries, sources and periods remain auditable.
Draft absolute anchors are versioned calibration parameters, not universal
investment thresholds. Known announcement dates after the current cutoff are
excluded; missing dates are flagged and prevent high confidence. Historical
revision replay and historical industry backtesting are not supported.

The six-point score window is separate from full detail history:

- Annual: completed FY; 3/5/10-year CAGR comparisons require positive endpoints.
- Half-year: H1 reported directly; H2 = FY - H1.
- Standalone quarter: Q1 reported directly; Q2 = H1 - Q1; Q3 = 9M - H1;
  Q4 = FY - 9M. Q4 inherits the annual report's availability, not a fabricated
  quarter-end disclosure date.
- TTM: current YTD + prior FY - prior same YTD (FY directly at year-end).

Only flows are subtracted; ratios are recomputed from matching flows. Missing
baselines stay null. YoY uses the same quarter/half/year/TTM, with non-positive
base flags. Pre-listing/backfilled history is display evidence, not investable
point-in-time history. Neither interim observations nor overlapping TTM points
are counted again in the long-term score. JSON copy retains full detail; AI
review receives anonymized evidence without identity or valuation/price fields.

### Free structured source assessment

Tushare is not required. CNInfo report PDFs require extraction and validation;
downloading a PDF is not an accepted structured metric source. Free structured
alternatives exist through [AKShare's documented Eastmoney and Sina report
adapters](https://akshare.akfamily.xyz/data/stock/stock.html). Eastmoney's public
JSON date/report endpoints returned all three statements during a bounded CATL
probe on 2026-10-09. This verifies one invocation, not a stability SLA, historic
revision completeness, sparse-zero semantics or a licensed redistribution right.
They are not silently mixed into AmazingData scoring. Validate schema, units,
revision/publication dates and sample reconciliation before enabling an adapter;
respect source terms and throttling. Existing AmazingData SDK share-structure,
pledge/freeze and security-status interfaces should be audited before adding a
provider.

### Read-only acceptance

From this service directory on 142:

```bash
PYTHONPATH=. ../../../venv/bin/python -m pytest tests -q
PYTHONPATH=. ../../../venv/bin/python scripts/validate_company_quality_readonly.py --full-universe --probe-free-source
```

The acceptance script uses production GETs and in-process computation only;
it bypasses Redis, does not trigger downloads or AI calls, and probes at most
two report rows per statement from the alternate source. The 2026-10-09 run
examined 4,927 companies, including CATL, Yanjin, Moutai, Muyuan and Gree. Strict
debt/sparse-field gates deliberately leave many companies with only a reference
score. Counts depend on the live universe and report revisions; re-run instead
of treating this sample as a permanent coverage guarantee.


