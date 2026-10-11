"""One fixed-weight operating score; optional precision metrics are evidence only."""
import statistics


def metric(label, module, weight, fields, anchors, *, lower=False):
    return dict(label=label, module=module, weight=weight, source_fields=fields,
                anchors=anchors, unit='ratio', lower_is_better=lower)


CORE_METRICS = {
    'adjusted_net_margin_recent': metric('扣非净利率 · 5年度中位数', 'profitability', 12,
        ['income.NET_PRO_AFTER_DED_NR_GL', 'income.OPERA_REV'], [(-.1, 0), (0, 20), (.05, 60), (.15, 90), (.25, 100)]),
    'gross_margin_recent': metric('毛利率 · 5年度中位数', 'profitability', 8,
        ['income.LESS_OPERA_COST', 'income.OPERA_REV'], [(0, 0), (.1, 40), (.2, 70), (.35, 90), (.5, 100)]),
    'adjusted_roe_recent': metric('扣非ROE · 4个平均权益年度中位数', 'profitability', 10,
        ['income.NET_PRO_AFTER_DED_NR_GL', 'balance_sheet.TOT_SHARE_EQUITY_EXCL_MIN_INT'],
        [(-.1, 0), (0, 20), (.1, 60), (.15, 85), (.25, 100)]),
    'cfo_margin_recent': metric('经营现金流率 · 5年度中位数', 'earnings_quality', 10,
        ['cashflow.NET_CASH_FLOW_OPERA_ACT', 'income.OPERA_REV'], [(-.1, 0), (0, 30), (.05, 65), (.15, 90), (.25, 100)]),
    'accruals_to_assets_recent': metric('应计利润/平均资产 · 4年度中位数', 'earnings_quality', 10,
        ['income.NET_PRO_AFTER_DED_NR_GL', 'cashflow.NET_CASH_FLOW_OPERA_ACT', 'balance_sheet.TOTAL_ASSETS'],
        [(-.05, 100), (0, 90), (.03, 60), (.08, 20), (.15, 0)], lower=True),
    'positive_cfo_year_ratio_recent': metric('经营现金流为正 · 5年度占比', 'earnings_quality', 5,
        ['cashflow.NET_CASH_FLOW_OPERA_ACT'], [(0, 0), (.6, 50), (.8, 80), (1, 100)]),
    'revenue_cagr_recent': metric('营业收入 · 4年CAGR', 'growth', 10,
        ['income.OPERA_REV'], [(-.1, 0), (0, 20), (.07, 50), (.13, 80), (.2, 98), (.3, 100)]),
    'adjusted_margin_change_recent': metric('扣非净利率 · 4年变化（百分点）', 'growth', 8,
        ['income.NET_PRO_AFTER_DED_NR_GL', 'income.OPERA_REV'], [(-.1, 0), (-.03, 20), (0, 60), (.03, 85), (.1, 100)]),
    'positive_profit_year_ratio_recent': metric('扣非利润为正 · 5年度占比', 'growth', 7,
        ['income.NET_PRO_AFTER_DED_NR_GL'], [(0, 0), (.4, 30), (.6, 55), (.8, 80), (1, 100)]),
    'liabilities_to_assets_recent': metric('资产负债率 · 5年度中位数', 'financial_health', 10,
        ['balance_sheet.TOTAL_LIAB', 'balance_sheet.TOTAL_ASSETS'], [(0, 100), (.3, 95), (.5, 80), (.7, 45), (1, 0)], lower=True),
    'current_ratio_recent': metric('流动比率 · 5年度中位数', 'financial_health', 5,
        ['balance_sheet.TOTAL_CUR_ASSETS', 'balance_sheet.TOTAL_CUR_LIAB'], [(0, 0), (.5, 20), (1, 50), (2, 85), (5, 100)]),
    'cash_to_assets_recent': metric('现金/总资产 · 5年度中位数', 'financial_health', 5,
        ['balance_sheet.CURRENCY_CAP', 'balance_sheet.TOTAL_ASSETS'], [(0, 0), (.05, 40), (.1, 65), (.2, 90), (.4, 100)]),
}


def calculate_core(cls, periods, income, balance, cashflow):
    """Five shared annual points; no pre-window opening values or imputation.

    Return undefined economic ratios as explicit risk treatments, never as
    invented numeric observations. Missing input still withholds the score.
    """
    tables = dict(income=income, balance_sheet=balance, cashflow=cashflow)
    risk_flags = []
    metrics = {}
    for code, cfg in CORE_METRICS.items():
        gaps, rows = [], []
        for period in periods:
            values = {}
            for source in cfg['source_fields']:
                statement, field = source.split('.')
                row = tables[statement].get(period, {})
                value = cls._revenue(row) if field == 'OPERA_REV' else cls._number(row.get(field))
                values[field] = value
                if value is None or (statement == 'balance_sheet' and field != 'TOT_SHARE_EQUITY_EXCL_MIN_INT' and value < 0):
                    gaps.append(dict(affected_period=period, source_period=period, role='reported',
                        statement_type=statement, statement_code=row.get('statement_code'), field=field,
                        raw_value=row.get(field), reason_code='missing_or_invalid_raw_field',
                        source_available_at=cls._available_date(row)))
            rows.append(values)
        raw, treatment, flags = None, None, []
        if not gaps and len(periods) == 5:
            revenues = [r.get('OPERA_REV') for r in rows]
            profits = [r.get('NET_PRO_AFTER_DED_NR_GL') for r in rows]
            cashflows = [r.get('NET_CASH_FLOW_OPERA_ACT') for r in rows]
            if code in {'adjusted_net_margin_recent', 'gross_margin_recent', 'cfo_margin_recent',
                        'revenue_cagr_recent', 'adjusted_margin_change_recent'} and any(r <= 0 for r in revenues):
                treatment = 'non_positive_revenue_risk'
            elif code == 'adjusted_net_margin_recent':
                raw = statistics.median(p / r for p, r in zip(profits, revenues))
            elif code == 'gross_margin_recent':
                raw = statistics.median((r['OPERA_REV'] - r['LESS_OPERA_COST']) / r['OPERA_REV'] for r in rows)
            elif code == 'adjusted_roe_recent':
                equity = [r['TOT_SHARE_EQUITY_EXCL_MIN_INT'] for r in rows]
                if any(e <= 0 for e in equity):
                    treatment = 'non_positive_equity_risk'
                else:
                    raw = statistics.median(profits[i] / ((equity[i-1] + equity[i]) / 2) for i in range(1, 5))
            elif code == 'cfo_margin_recent':
                raw = statistics.median(c / r for c, r in zip(cashflows, revenues))
            elif code == 'accruals_to_assets_recent':
                assets = [r['TOTAL_ASSETS'] for r in rows]
                if any(a <= 0 for a in assets):
                    treatment = 'non_positive_assets_risk'
                else:
                    raw = statistics.median((profits[i] - cashflows[i]) / ((assets[i-1] + assets[i]) / 2) for i in range(1, 5))
            elif code == 'positive_cfo_year_ratio_recent':
                raw = sum(c > 0 for c in cashflows) / 5
            elif code == 'revenue_cagr_recent':
                raw = (revenues[-1] / revenues[0]) ** .25 - 1
                flags.append('four_year_cagr_from_five_annual_points')
            elif code == 'adjusted_margin_change_recent':
                raw = profits[-1] / revenues[-1] - profits[0] / revenues[0]
                flags.append('margin_change_not_profit_cagr')
            elif code == 'positive_profit_year_ratio_recent':
                raw = sum(p > 0 for p in profits) / 5
            elif code in {'liabilities_to_assets_recent', 'cash_to_assets_recent'}:
                if any(r['TOTAL_ASSETS'] <= 0 for r in rows):
                    treatment = 'non_positive_assets_risk'
                else:
                    numerator = 'TOTAL_LIAB' if code == 'liabilities_to_assets_recent' else 'CURRENCY_CAP'
                    raw = statistics.median(r[numerator] / r['TOTAL_ASSETS'] for r in rows)
            elif code == 'current_ratio_recent':
                # A disclosed zero denominator is not a missing debt field.
                # Map each disclosed ratio to its bounded score before median;
                # keep the reported zero in evidence, not an invented ratio.
                annual_scores = [100 if r['TOTAL_CUR_LIAB'] == 0 else cls._absolute_score(
                    r['TOTAL_CUR_ASSETS'] / r['TOTAL_CUR_LIAB'], cfg['anchors']) for r in rows]
                raw = (statistics.median(r['TOTAL_CUR_ASSETS'] / r['TOTAL_CUR_LIAB'] for r in rows)
                       if all(r['TOTAL_CUR_LIAB'] > 0 for r in rows) else None)
                if raw is None:
                    treatment = 'disclosed_zero_current_liabilities'
                    flags.append('annual_bounded_scores_for_disclosed_zero_denominator')
            if treatment and treatment != 'disclosed_zero_current_liabilities':
                risk_flags.append(treatment)
        status = 'missing' if gaps or len(periods) != 5 else 'risk' if treatment and treatment != 'disclosed_zero_current_liabilities' else 'valid'
        absolute = (statistics.median(annual_scores) if treatment == 'disclosed_zero_current_liabilities'
                    else 0.0 if status == 'risk' else cls._absolute_score(raw, cfg['anchors']) if raw is not None else None)
        metrics[code] = dict(code=code, **{k: cfg[k] for k in ('label', 'module', 'weight', 'unit', 'source_fields')},
            role='scored', status=status, reason_code=('missing_core_raw_fields' if gaps else
                'incomplete_shared_annual_window' if len(periods) != 5 else treatment),
            raw_value=round(raw, 8) if raw is not None else None, absolute_score=absolute,
            relative_score=None, metric_score=None, contribution=None, peer=None,
            calculation_flags=flags, reporting_periods=list(periods), data_gaps=gaps,
            source_max_available_at=max((cls._available_date(tables[s.split('.')[0]].get(p, {})) or ''
                for p in periods for s in cfg['source_fields']), default='') or None)
    if len(periods) == 5:
        latest = periods[-1]
        profit = cls._number(income.get(latest, {}).get('NET_PRO_AFTER_DED_NR_GL'))
        cfo = cls._number(cashflow.get(latest, {}).get('NET_CASH_FLOW_OPERA_ACT'))
        if profit is not None and profit <= 0:
            risk_flags.append('latest_adjusted_profit_non_positive')
        if cfo is not None and cfo < 0:
            risk_flags.append('latest_operating_cashflow_negative')
    return metrics, sorted(set(risk_flags))
