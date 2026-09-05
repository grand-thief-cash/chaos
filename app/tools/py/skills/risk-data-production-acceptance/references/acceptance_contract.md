# Risk data acceptance contract

## Verdict model

- `INFO`: operational context retained in the report but excluded from the data-sufficiency verdict.
- `PASS`: the landed dataset is usable for the current risk-layer scope.
- `WARN`: usable with a documented limitation that does not corrupt the current risk result.
- `FAIL`: incomplete core coverage, stale critical data, or unresolved structural quality errors.

Any `FAIL` makes the overall verdict `FAIL`. Warnings do not block Phase 1 only when the user explicitly accepts them or the report shows a usable degraded path.

## Hard gates

| Gate | Pass rule |
| --- | --- |
| Runtime | Artemis, PhoenixA, and Cronjob containers are present and identifiable |
| Scheduler state | Task existence, enablement, and recent outcomes are reported as `INFO`; they never change the landed-data verdict |
| A-share identity | Active SH/SZ stock registry is internally unique and contains roughly the full listed universe; BJ is excluded from this scope |
| A-share daily bars | Registry coverage is complete, watermark is within four calendar days, extension rows match base rows, and material OHLC bounds are valid |
| A-share core indices | `000001`, `000016`, `000300`, `000688`, `000852`, `000905`, `399001`, and `399006` are all present and within four calendar days. `000985` is observed but is not one of these eight |
| Adjust factors | Active SH/SZ coverage is complete, factors are positive, and missing symbols are explicit. Coverage below 99.5% is a hard failure; 99.5% to below 100% is a warning pending an explicit exception |
| Industry structure and bars | 31 Shenwan level-1 categories exist; constituents and industry bars cover the current taxonomy; current bars have valid OHLC |
| Industry weights | At least all 31 level-1 industries are represented and current. Broader level-2/3 completion is reported as reservoir progress |
| Global indices | SPX, NDX, HSI, HSTECH, KS11, TWII, N225, SOX, and VIX are current and each has enough history for rolling risk features. Fewer than 250 rows is a hard failure |
| Global FX/commodities | USDCNY, USDCNH, USDJPY, and USDKRW each contain at least 2,500 rows, are current, and have zero material OHLC-bound violations; core commodity series meet the same freshness and OHLC-bound rules. Legitimate negative commodity prices such as WTI in April 2020 are allowed |
| Domestic stress | Margin, northbound flow, six currently supported ETF-style QVIX series, and exchange option statistics are current. Source-limited index QVIX series must be explicitly degraded or replaced |
| CFFEX replacement | IO/MO/HO raw option history is present when claimed as the replacement path. A one-month canary is a warning, not completed history; task enablement is reported separately and does not alter data sufficiency |
| Financial statements | Balance sheet, cash flow, and income cover at least 99% of active SH/SZ stocks. Profit notice coverage and event-driven profit express coverage are reported separately |
| Macro | The 12 Phase-0 GDP and government-rate series contain data; market-rate watermarks are current and GDP is available at its natural frequency |
| Corporate actions | Dividend and rights-issue datasets are non-empty, with security coverage reported |
| Research objects | Downloaded metadata object-key count equals the MinIO object count. Pending and error rows remain visible |

## Material OHLC test

For a row with non-null prices:

```text
high + epsilon >= max(open, close, low)
low  - epsilon <= min(open, close, high)
all prices >= 0
epsilon = max(abs(open), abs(high), abs(low), abs(close), 1) * 1e-6
```

This tolerance removes harmless decimal-rounding differences while still catching swapped or inconsistent historical bounds.

Two dataset-specific rules override the generic non-negative rule:

- Commodity futures may be negative when the historical market price was genuinely negative; high/low enclosure must still hold.
- QVIX may contain explicitly null open/high/low with a valid non-negative close. These close-only historical observations are counted and reported, but do not fail data sufficiency. A missing or negative close still fails.

## Freshness

The default thresholds use calendar days so the report behaves sensibly on weekends:

- China stock/index/industry/option daily data: at most 4 days old.
- Global daily market data and domestic stress inputs: at most 7 days old.
- Quarterly or annual financial/macro observations: evaluated by natural reporting frequency, not daily freshness.

When the exchange holiday calendar is known to explain a larger gap, retain the measured age and downgrade only through an explicit, documented exception.

## Phase decision

Recommend Phase 1 only when:

1. Every hard gate passes.
2. Remaining warnings are understood and do not cause silent missing-to-zero behavior.
3. The report and its JSON evidence are retained for comparison after the next deployment.
