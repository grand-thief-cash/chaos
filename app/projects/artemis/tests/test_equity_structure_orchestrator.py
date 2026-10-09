"""Equity-structure orchestrator-ization tests (v0.58.0).

Covers the parent plan (registry chunking, timeout override, fail-closed on
empty registry) and the child's parent-planned vs legacy offset paths.
"""
import pandas as pd

from artemis.consts import DeptServices
from artemis.engines.task_engine.download.zh.stock_zh_a_equity_structure import (
    StockZHAEquityStructure,
    StockZHAEquityStructureChild,
)


class _Logger:
    def __init__(self):
        self.messages = []

    def info(self, msg):
        self.messages.append(msg)

    def warning(self, msg):
        self.messages.append(msg)


class _Phoenix:
    def __init__(self, securities):
        self._securities = securities

    def get_securities(self, **kwargs):
        return dict(self._securities)


class _Ctx:
    def __init__(self, securities, params=None):
        self.run_id = "eq-run-001"
        self.logger = _Logger()
        self.status = None
        self.error = None
        self.failed_phase = None
        self.params = params or {}
        self.dept_http = {DeptServices.PHOENIXA: _Phoenix(securities)}

    def fail(self, msg, phase=''):
        self.error = str(msg)
        self.failed_phase = phase


def _registry(n):
    return {
        i + 1: {'symbol': f'{100000 + i:06d}', 'exchange': 'SZ'}
        for i in range(n)
    }


class TestEquityStructureParentPlan:

    def test_plan_chunks_with_smaller_default(self):
        securities = _registry(5)
        ctx = _Ctx(securities, params={'codes_per_child': 2, 'child_timeout_seconds': 300})
        specs = StockZHAEquityStructure().plan(ctx)

        assert ctx.error is None
        assert [len(s['params']['code_list']) for s in specs] == [2, 2, 1]
        assert all(s['key'] == 'STOCK_ZH_A_EQUITY_STRUCTURE_CHILD' for s in specs)
        assert all(s['timeout_seconds'] == 300 for s in specs)
        for s in specs:
            assert set(s['params']['security_map']) == set(s['params']['code_list'])

    def test_plan_default_chunk_is_50_codes(self):
        ctx = _Ctx(_registry(3))
        specs = StockZHAEquityStructure().plan(ctx)
        assert len(specs) == 1
        assert len(specs[0]['params']['code_list']) == 3
        assert specs[0]['timeout_seconds'] == 900

    def test_plan_empty_registry_fails_closed(self):
        ctx = _Ctx({})
        assert StockZHAEquityStructure().plan(ctx) == []
        assert 'empty security_map' in ctx.error

    def test_retry_settings_are_forwarded(self):
        ctx = _Ctx(_registry(2), params={'amazing_data_query_max_attempts': 2,
                                       'amazing_data_query_initial_backoff_seconds': 0})
        spec = StockZHAEquityStructure().plan(ctx)[0]
        assert spec['params']['amazing_data_query_max_attempts'] == 2
        assert spec['params']['amazing_data_query_initial_backoff_seconds'] == 0


class TestEquityStructureChildPaths:

    def test_transient_query_retry(self):
        child = StockZHAEquityStructureChild()
        ctx = _Ctx(_registry(1), params={'amazing_data_query_max_attempts': 2,
                                       'amazing_data_query_initial_backoff_seconds': 0})
        calls = []
        def fetch(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise ConnectionError('temporary provider failure')
            return pd.DataFrame()
        child._info_data = type('Info', (), {'get_equity_structure': staticmethod(fetch)})()
        assert isinstance(child.execute(ctx), pd.DataFrame)
        assert len(calls) == 2
        assert ctx.error is None

    def test_child_uses_parent_chunk_without_registry_call(self):
        child = StockZHAEquityStructureChild()
        ctx = _Ctx({})  # empty registry — must not be consulted
        ctx.params = {
            'code_list': ['000001.SZ'],
            'security_map': {'000001.SZ': {'symbol': '000001', 'exchange': 'SZ', 'security_id': 1}},
        }
        captured = {}

        child._info_data = type('_FakeInfoData', (), {})()

        def _fake_get(codes, **kwargs):
            captured['codes'] = list(codes)
            captured['kwargs'] = kwargs
            return pd.DataFrame([{
                'MARKET_CODE': '000001.SZ',
                'ANN_DATE': '20230101',
                'CHANGE_DATE': '20230101',
                'CURRENT_SIGN': 1,
                'IS_VALID': 1,
                'LIMITED_SHARES': 100.0,
            }])

        child._info_data.get_equity_structure = _fake_get
        result = child.execute(ctx)

        assert ctx.error is None
        assert captured['codes'] == ['000001.SZ']
        # Default 2010 backfill window still applied.
        assert captured['kwargs']['begin_date'] == 20100101
        rows = child.post_process(ctx, result)
        assert len(rows) == 1
        assert rows[0]['security_id'] == 1
        assert rows[0]['data_json']['LIMITED_SHARES'] == 100.0

    def test_child_legacy_offset_path_when_no_chunk_params(self):
        child = StockZHAEquityStructureChild()
        ctx = _Ctx(_registry(30), params={'symbol_offset': 2, 'max_symbols_per_run': 3})
        captured = {}

        child._info_data = type('_FakeInfoData', (), {})()
        child._info_data.get_equity_structure = lambda codes, **kwargs: captured.update(
            codes=list(codes), kwargs=kwargs,
        ) or pd.DataFrame()

        child.execute(ctx)
        assert ctx.error is None
        assert len(captured['codes']) == 3
        # offset 2 of sorted codes 100000..100029
        assert captured['codes'][0] == '100002.SZ'
