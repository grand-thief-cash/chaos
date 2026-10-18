"""Validate the economic facts actually used by an immutable daily checkpoint."""
from aegis.domain.daily_pressure import vix_input

FACT_FIELDS = ('metric','source','provider_identity','frequency','observation_date','unit','value')

def same_daily_fact(original, current):
    return original is not None and current is not None and all(original[key] == current[key] for key in FACT_FIELDS)

def validate_processed_inputs(checkpoint, bars, observations, *, vix_bars=None, vix_observations=()):
    by_day = {row['observation_date']:row for row in bars}
    by_id = {row['observation_id']:row for row in observations}
    for used in checkpoint['recent_closes']:
        original = by_id.get(used['observation_id'])
        current = by_day.get(used['session'])
        if not same_daily_fact(original,current) or original['value'] != used['value']:
            raise ValueError('Missing or revised processed inputs require explicit replay')
    if vix_bars is None:
        return
    prior_day = checkpoint['recent_closes'][-2]['session'] if len(checkpoint['recent_closes'])>1 else None
    previous = checkpoint['vix_input']
    current = vix_input(vix_bars,prior_day)
    if previous == current:
        return
    # Keep old evidence IDs unchanged. Only unused metadata may be enriched;
    # different VIX levels, dates, identities, or a late new input still fail.
    if previous is None or current is None or previous['change'] != current['change'] or previous['source_session'] != current['source_session']:
        raise ValueError('Revised VIX inputs require explicit replay')
    by_id = {row['observation_id']:row for row in vix_observations}
    if any(not same_daily_fact(by_id.get(old),by_id.get(new))
           for old,new in zip(previous['observation_ids'],current['observation_ids'],strict=True)):
        raise ValueError('Revised VIX inputs require explicit replay')
