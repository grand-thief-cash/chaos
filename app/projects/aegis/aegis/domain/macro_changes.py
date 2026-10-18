"""Display macro movement magnitude independently of equity pressure."""
import math

BANDS = {'US2Y': ('bp', 10., 20.), 'US10Y': ('bp', 10., 20.),
         'US30Y': ('bp', 10., 20.), 'BRENT': ('percent', 3., 5.), 'DXY': ('percent', 1., 1.5)}


def movement(metric, change):
    if metric not in BANDS or change is None:
        return None
    unit, low, high = BANDS[metric]
    value = float(change['value'])
    if change['unit'] != unit or not math.isfinite(value):
        return None
    level = 2 if abs(value)+1e-9 >= high else 1 if abs(value)+1e-9 >= low else 0
    return {'level': level, 'direction': 'UP' if value > 0 else 'DOWN' if value < 0 else 'UNCHANGED',
            'value': value, 'unit': unit, 'watch_band': low, 'large_band': high}
