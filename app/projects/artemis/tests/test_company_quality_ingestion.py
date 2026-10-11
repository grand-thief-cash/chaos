"""Main-source ingestion contract used by Company Quality."""
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd

from artemis.engines.task_engine.download.zh.stock_zh_a_balance_sheet import StockZHABalanceSheetChild


def test_both_variants_preserve_raw_zero_without_filling_null():
    task = StockZHABalanceSheetChild()
    task._security_map = {'600519.SH': {'symbol': '600519', 'exchange': 'SH', 'security_id': 2}}
    original = {'MARKET_CODE': '600519.SH', 'STATEMENT_TYPE': '1', 'REPORT_TYPE': '4',
                'REPORTING_PERIOD': '20201231', 'ANN_DATE': '20210401',
                'ACTUAL_ANN_DATE': '20210401', 'COMP_TYPE_CODE': 1,
                'LEASE_LIABILITY': float('nan'), 'ST_BORROWING': 0.0}
    adjusted = {**original, 'STATEMENT_TYPE': '4', 'ANN_DATE': '20220401',
                'ACTUAL_ANN_DATE': '20220401', 'LEASE_LIABILITY': 123.0}
    ctx = SimpleNamespace(run_id='test', logger=Mock())
    records = task.post_process(ctx, {'test': pd.DataFrame([original, adjusted])})
    assert len(records) == 2
    by_code = {row['statement_code']: row for row in records}
    assert set(by_code) == {'1', '4'}
    assert 'LEASE_LIABILITY' not in by_code['1']['data_json']
    assert by_code['1']['data_json']['ST_BORROWING'] == 0
    assert by_code['4']['data_json']['LEASE_LIABILITY'] == 123
    assert by_code['4']['ann_date'] == '2022-04-01'
