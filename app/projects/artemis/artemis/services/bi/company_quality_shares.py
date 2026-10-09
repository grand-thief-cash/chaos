"""Reconstruct comparable adjusted-profit EPS from raw share-change events.

Not reported basic/diluted EPS: calendar-day weighted total shares, restated
only for implemented bonus/capitalization events. Cash dividends, rights issues
and new issuance are never price-adjustment factors. Fail closed on ambiguity.
"""
from datetime import date, timedelta
import math


def number(value):
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (TypeError, ValueError):
        return None


def day(value):
    value = str(value or '')[:10]
    if len(value) == 8 and value.isdigit():
        value = f'{value[:4]}-{value[4:6]}-{value[6:]}'
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def reconstruct_eps(periods, income, balance, equity_rows, dividends, cutoff):
    evidence = {'method': 'calendar_day_weighted_total_shares_bonus_restated',
                'source': 'amazing_data', 'equity_share_unit_scale': 10000,
                'reported_basic_or_diluted_eps': False, 'annual': [], 'bonus_events': []}
    def missing(reason):
        evidence['status'] = 'missing'
        evidence['reason_code'] = reason
        return None, evidence
    if len(periods) != 6 or any(int(b[:4]) - int(a[:4]) != 1 for a,b in zip(periods, periods[1:])):
        return missing('share_history_requires_6_annual_periods')
    start = date(int(periods[0][:4]), 1, 1)
    end = day(periods[-1])
    cutoff = day(cutoff)
    if not equity_rows:
        return missing('share_history_missing')
    changes = {}
    for row in equity_rows:
        if number(row.get('is_valid')) == 0:
            continue
        announced = day(row.get('ann_date'))
        effective = day(row.get('EX_CHANGE_DATE')) or day(row.get('change_date'))
        if not announced or not effective or number(row.get('is_valid')) != 1:
            return missing('share_event_date_or_validity_unknown')
        if announced > cutoff or effective > end:
            continue
        shares = number(row.get('TOT_SHARE'))
        if shares is None or shares <= 0:
            return missing('share_event_amount_invalid')
        old = changes.get(effective)
        if old and announced == old['announced'] and abs(shares * 10000 - old['shares']) > 1:
            return missing('conflicting_share_revisions')
        if not old or announced >= old['announced']:
            changes[effective] = {'announced': announced, 'shares': shares * 10000,
                                  'reason': str(row.get('SHARE_CHANGE_REASON') or '')}
    if not changes or not any(d <= start for d in changes):
        return missing('share_opening_history_missing')
    bonuses = {}
    for row in dividends:
        if str(row.get('progress_code')) != '3':
            continue
        announced = day(row.get('ann_date'))
        effective = day(row.get('DATE_EX'))
        if not announced or announced > cutoff:
            return missing('dividend_publication_date_unknown')
        if not effective or not start <= effective <= end:
            continue
        ratio = number(row.get('DVD_PER_SHARE_STK'))
        if ratio is None or ratio < 0:
            return missing('bonus_ratio_unknown')
        if not ratio:
            continue
        if effective in bonuses and not math.isclose(bonuses[effective], ratio, abs_tol=1e-8):
            return missing('conflicting_bonus_ratios')
        bonuses[effective] = ratio
    ordered = sorted(changes)
    for effective in ordered:
        if start <= effective <= end:
            reason = changes[effective]['reason'].split(',')
            if any(code in {'F1', 'F2', 'SG', 'ZZ', 'SGZZ'} for code in reason) and effective not in bonuses:
                return missing('bonus_event_not_reconciled')
    for effective, ratio in bonuses.items():
        preceding = [d for d in ordered if d < effective]
        if effective not in changes or not preceding:
            return missing('bonus_event_not_reconciled')
        before = changes[preceding[-1]]['shares']
        after = changes[effective]['shares']
        if not math.isclose(after / before, 1 + ratio, rel_tol=1e-4):
            return missing('bonus_share_ratio_mismatch')
        evidence['bonus_events'].append({'ex_date': effective.isoformat(), 'shares_per_share': ratio})
    for p in periods:
        first, last = date(int(p[:4]), 1, 1), day(p)
        prior = [d for d in ordered if d <= first]
        if not prior:
            return missing('share_opening_history_missing')
        dates = [first] + [d for d in ordered if first < d <= last] + [last + timedelta(days=1)]
        weighted = 0
        for left, right in zip(dates, dates[1:]):
            shares = changes[max(d for d in ordered if d <= left)]['shares']
            factor = math.prod(1 + ratio for effective, ratio in bonuses.items() if left < effective <= end)
            weighted += shares * factor * (right - left).days
        weighted /= (last - first).days + 1
        closing = changes[max(d for d in ordered if d <= last)]['shares']
        reported = number(balance.get(p, {}).get('TOT_SHARE'))
        if reported is None or not math.isclose(closing, reported, rel_tol=1e-4, abs_tol=1):
            evidence['reconciliation_failure'] = {'period': p, 'equity_closing_shares': closing,
                                                   'financial_closing_shares': reported,
                                                   'relative_tolerance': .0001}
            return missing('share_financial_reconciliation_failed')
        profit = number(income.get(p, {}).get('NET_PRO_AFTER_DED_NR_GL'))
        if profit is None:
            return missing('adjusted_profit_missing')
        evidence['annual'].append({'period': p, 'adjusted_net_profit': profit,
                                   'weighted_shares_bonus_restated': weighted,
                                   'closing_shares': closing, 'financial_closing_shares': reported,
                                   'reconstructed_adjusted_eps': profit / weighted})
    first, last = evidence['annual'][0]['reconstructed_adjusted_eps'], evidence['annual'][-1]['reconstructed_adjusted_eps']
    if first <= 0 or last <= 0:
        return missing('non_positive_cagr_endpoint')
    value = (last / first) ** .2 - 1
    evidence.update(status='valid', reason_code=None, cagr_5y=value,
                    limitation='Reconstructed total-share EPS, not reported basic/diluted EPS; current-known event revisions only.')
    return value, evidence
