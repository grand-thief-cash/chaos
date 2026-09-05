import csv
import io
import math
import zipfile
from datetime import date

import pytest

from artemis.consts import DeptServices
from artemis.engines.task_engine.download.zh.cffex_index_option_qvix import (
    CFFEXIndexOptionQVIX,
    CFFEXIndexOptionQVIXChild,
    QVIXTenorUnavailable,
    _calculate_qvix,
    _parse_archive,
)


class Logger:
    def info(self, _message):
        pass


class Ctx:
    def __init__(self, params=None, phoenix=None):
        self.params = params or {}
        self.run_id = "cffex-test"
        self.logger = Logger()
        self.dept_http = {DeptServices.PHOENIXA: phoenix} if phoenix else {}
        self.failure = None

    def fail(self, message, **kwargs):
        self.failure = (str(message), kwargs)


def _normal_cdf(value):
    return 0.5 * (1.0 + math.erf(value / math.sqrt(2.0)))


def _black_price(forward, strike, term, volatility, option_type):
    deviation = volatility * math.sqrt(term)
    d1 = (math.log(forward / strike) + 0.5 * deviation * deviation) / deviation
    d2 = d1 - deviation
    if option_type == "C":
        return forward * _normal_cdf(d1) - strike * _normal_cdf(d2)
    return strike * _normal_cdf(-d2) - forward * _normal_cdf(-d1)


def _constant_vol_rows():
    trade_date = date(2026, 8, 3)
    rows = []
    for contract_month, expiration in (
        ("202608", date(2026, 8, 21)),
        ("202609", date(2026, 9, 18)),
    ):
        term = (expiration - trade_date).days / 365.0
        for strike in range(2000, 6100, 100):
            for option_type in ("C", "P"):
                rows.append({
                    "contract_code": f"IO{contract_month[2:]}-{option_type}-{strike}",
                    "trade_date": str(trade_date),
                    "product_code": "IO",
                    "contract_month": contract_month,
                    "option_type": option_type,
                    "strike_price": float(strike),
                    "settlement_price": _black_price(
                        4000.0, float(strike), term, 0.20, option_type,
                    ),
                    "volume": 10,
                    "open_interest": 100,
                })
    return rows


def test_cffex_qvix_recovers_constant_model_volatility():
    value = _calculate_qvix(
        _constant_vol_rows(),
        "2026-08-03",
        "IO",
        {
            "risk_free_rate": 0,
            "target_days": 30,
            "minimum_days_to_expiry": 7,
            "minimum_volume": 1,
            "minimum_open_interest": 1,
        },
    )
    assert abs(value - 20.0) < 0.35


def test_cffex_qvix_marks_launch_period_without_short_tenor_unavailable():
    trade_date = date(2019, 12, 23)
    rows = []
    for contract_month, expiration in (
        ("202002", date(2020, 2, 21)),
        ("202003", date(2020, 3, 20)),
    ):
        term = (expiration - trade_date).days / 365.0
        for strike in range(2000, 6100, 100):
            for option_type in ("C", "P"):
                rows.append({
                    "contract_code": (
                        f"IO{contract_month[2:]}-{option_type}-{strike}"
                    ),
                    "trade_date": str(trade_date),
                    "product_code": "IO",
                    "contract_month": contract_month,
                    "option_type": option_type,
                    "strike_price": float(strike),
                    "settlement_price": _black_price(
                        4000.0, float(strike), term, 0.20, option_type,
                    ),
                    "volume": 10,
                    "open_interest": 100,
                })
    with pytest.raises(QVIXTenorUnavailable):
        _calculate_qvix(
            rows,
            "2019-12-23",
            "IO",
            {
                "risk_free_rate": 0,
                "target_days": 30,
                "minimum_days_to_expiry": 1,
                "max_target_extrapolation_days": 7,
                "minimum_volume": 1,
                "minimum_open_interest": 1,
            },
        )


def test_cffex_qvix_marks_forward_below_listed_strikes_unavailable():
    rows = []
    for strike in (2000.0, 2100.0, 2200.0):
        for option_type, settlement_price in (("C", 1.0), ("P", 101.0)):
            rows.append({
                "contract_code": f"IO2609-{option_type}-{int(strike)}",
                "trade_date": "2026-08-03",
                "product_code": "IO",
                "contract_month": "202609",
                "option_type": option_type,
                "strike_price": strike,
                "settlement_price": settlement_price,
                "volume": 10,
                "open_interest": 100,
            })

    with pytest.raises(
        QVIXTenorUnavailable,
        match="no strike at or below the forward level",
    ):
        _calculate_qvix(
            rows,
            "2026-08-03",
            "IO",
            {
                "risk_free_rate": 0,
                "target_days": 30,
                "minimum_days_to_expiry": 1,
                "minimum_volume": 1,
                "minimum_open_interest": 1,
                "expiration_overrides": {"202609": "2026-09-02"},
            },
        )


def test_cffex_archive_parser_keeps_official_contract_fields():
    header = [
        "合约代码", "今开盘", "最高价", "最低价", "成交量", "成交金额",
        "持仓量", "持仓变化", "今收盘", "今结算", "前结算", "涨跌1",
        "涨跌2", "Delta",
    ]
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(header)
    writer.writerow([
        "IO2609-C-4000", "120", "130", "110", "25", "300.5", "80",
        "3", "125", "126", "119", "6", "7", "0.51",
    ])
    writer.writerow([
        "IF2609", "4000", "4010", "3990", "100", "10", "200", "5",
        "4005", "4004", "3998", "7", "6", "",
    ])
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as archive:
        archive.writestr("20260803_1.csv", output.getvalue().encode("gb18030"))
    rows = _parse_archive(payload.getvalue(), {
        "month": "202608",
        "products": ["IO"],
        "start_dates": {"IO": "2026-08-03"},
        "end_dates": {"IO": "2026-08-03"},
    })
    assert rows == [{
        "contract_code": "IO2609-C-4000",
        "trade_date": "2026-08-03",
        "product_code": "IO",
        "contract_month": "202609",
        "option_type": "C",
        "strike_price": 4000.0,
        "open": 120.0,
        "high": 130.0,
        "low": 110.0,
        "volume": 25,
        "turnover": 300.5,
        "open_interest": 80,
        "open_interest_change": 3,
        "close": 125.0,
        "settlement_price": 126.0,
        "previous_settlement_price": 119.0,
        "change1": 6.0,
        "change2": 7.0,
        "delta": 0.51,
        "source_file": "20260803_1.csv",
    }]


def test_cffex_parent_uses_older_raw_or_derived_watermark():
    class Phoenix:
        def get_cffex_index_option_last_updates(self, products):
            assert products == ["IO"]
            return {"IO": "2026-07-31"}

        def get_qvix_last_updates(self, symbols, source=None):
            assert symbols == ["300INDEX"]
            assert source == "CFFEX"
            return {"300INDEX": "2026-08-02"}

    ctx = Ctx({
        "products": ["IO"],
        "start_date": "2019-12-23",
        "end_date": "2026-08-31",
        "max_months_per_run": 1,
    }, Phoenix())
    CFFEXIndexOptionQVIX().load_dynamic_parameters(ctx)
    assert ctx.params["effective_start_dates"] == {"IO": "2026-08-01"}
    assert ctx.params["requests"] == [{
        "month": "202608",
        "products": ["IO"],
        "start_dates": {"IO": "2026-08-01"},
        "end_dates": {"IO": "2026-08-31"},
    }]


def test_cffex_parent_explicit_replay_ignores_existing_watermarks():
    class Phoenix:
        def get_cffex_index_option_last_updates(self, products):
            assert products == ["IO"]
            return {"IO": "2026-08-31"}

        def get_qvix_last_updates(self, symbols, source=None):
            assert symbols == ["300INDEX"]
            assert source == "CFFEX"
            return {"300INDEX": "2026-08-31"}

    ctx = Ctx({
        "products": ["IO"],
        "start_date": "2019-12-23",
        "end_date": "2024-01-31",
        "replay_start_date": "2024-01-01",
        "max_months_per_run": 24,
    }, Phoenix())
    CFFEXIndexOptionQVIX().load_dynamic_parameters(ctx)
    assert ctx.params["effective_start_dates"] == {"IO": "2024-01-01"}
    assert ctx.params["requests"] == [{
        "month": "202401",
        "products": ["IO"],
        "start_dates": {"IO": "2024-01-01"},
        "end_dates": {"IO": "2024-01-31"},
    }]


def test_cffex_sink_batches_raw_before_calculated_qvix():
    class Phoenix:
        def __init__(self):
            self.calls = []

        def upsert_cffex_index_option_daily(self, *, rows, run_id):
            self.calls.append(("raw", len(rows), run_id))
            return True

        def upsert_qvix_daily(self, *, rows, run_id):
            self.calls.append(("qvix", len(rows), run_id))
            return True

    phoenix = Phoenix()
    ctx = Ctx({"sink_batch_size": 2}, phoenix)
    CFFEXIndexOptionQVIXChild().sink(ctx, {
        "raw_rows": [{"row": index} for index in range(5)],
        "qvix_rows": [{"row": 1}, {"row": 2}],
    })
    assert phoenix.calls == [
        ("raw", 2, "cffex-test"),
        ("raw", 2, "cffex-test"),
        ("raw", 1, "cffex-test"),
        ("qvix", 2, "cffex-test"),
    ]


def test_cffex_sink_persists_raw_before_reporting_calculation_failure():
    class Phoenix:
        def __init__(self):
            self.calls = []

        def upsert_cffex_index_option_daily(self, *, rows, run_id):
            self.calls.append(("raw", len(rows), run_id))
            return True

        def upsert_qvix_daily(self, *, rows, run_id):
            self.calls.append(("qvix", len(rows), run_id))
            return True

    phoenix = Phoenix()
    ctx = Ctx({"sink_batch_size": 2}, phoenix)
    CFFEXIndexOptionQVIXChild().sink(ctx, {
        "raw_rows": [{"row": 1}, {"row": 2}, {"row": 3}],
        "qvix_rows": [],
        "calculation_errors": ["CFFEX IO QVIX failed for 2026-09-04"],
    })
    assert phoenix.calls == [
        ("raw", 2, "cffex-test"),
        ("raw", 1, "cffex-test"),
    ]
    assert ctx.failure == (
        "CFFEX IO QVIX failed for 2026-09-04",
        {"phase": "calculate_qvix"},
    )
