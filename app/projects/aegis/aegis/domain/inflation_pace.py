"""Observed CPI momentum, compounded from rounded SA monthly changes.

These estimates describe recent inflation; they are not forecasts or alert
thresholds. Each calculation retains its six monthly inputs and source IDs.
"""
from datetime import date
from decimal import Decimal

from aegis.domain.macro_release import available_time, capture_order, utc_time

METRICS = ('CPI_HEADLINE_MOM_SA', 'CPI_CORE_MOM_SA')


def month_shift(period, offset):
    day = date.fromisoformat(period + '-01')
    index = day.year * 12 + day.month - 1 + offset
    return f'{index // 12:04d}-{index % 12 + 1:02d}'


def compound(months):
    if len(months) != 3 or any(r is None for r in months):
        return None
    factor = Decimal(1)
    for row in months:
        factor *= 1 + Decimal(str(row['actual'])) / 100
    return {'cumulative_pct': float((factor - 1) * 100),
            'annualized_pct': float((factor ** 4 - 1) * 100)}


def inflation_pace(journal, current, as_of):
    at = utc_time(as_of)
    result = []
    for metric in METRICS:
        anchor = current.get(metric)
        if not anchor or anchor['actual'] is None or not anchor.get('reference_period'):
            continue
        end = anchor['reference_period']
        periods = [month_shift(end, offset) for offset in range(-5, 1)]
        source = anchor['actual_source']
        candidates = [r for r in journal if r['metric'] == metric and r['source'] == source
                      and r.get('unit', 'percent') == 'percent' and r.get('reference_period') in periods
                      and r['actual'] is not None and utc_time(r['scheduled_at']) <= utc_time(r['first_seen_at'])
                      and available_time(r) <= at]
        by_month = {}
        for row in candidates:
            period = row['reference_period']
            if period not in by_month or capture_order(row) > capture_order(by_month[period]):
                by_month[period] = row
        inputs = [{k: by_month[p].get(k) for k in
                   ('reference_period', 'actual', 'observation_id', 'first_seen_at', 'received_at')}
                  if p in by_month else None for p in periods]
        recent, previous = compound(inputs[3:]), compound(inputs[:3])
        result.append({'metric': metric, 'end_period': end, 'source': source,
                       'recent_periods': periods[3:], 'previous_periods': periods[:3],
                       'recent': recent, 'previous': previous,
                       'annualized_change_pp': float(Decimal(str(recent['annualized_pct'])) - Decimal(str(previous['annualized_pct'])))
                       if recent and previous else None,
                       'months': inputs, 'missing_periods': [p for p in periods if p not in by_month],
                       'basis': 'COMPOUNDED_ROUNDED_MONTHLY_SA', 'unit': 'percent'})
    return result
