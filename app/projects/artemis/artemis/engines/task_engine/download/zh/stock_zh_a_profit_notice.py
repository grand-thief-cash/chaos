import pandas as pd

from artemis.consts import TaskCode
from artemis.engines.task_engine.download.zh.base_financial_statement import (
    BaseFinancialStatementParent,
    BaseFinancialStatementTask,
)
from artemis.engines.task_engine.download.zh.utils import normalize_date_yyyymmdd


class StockZHAProfitNotice(BaseFinancialStatementParent):
    """下载沪深A股业绩预告数据（来源：AmazingData InfoData get_profit_notice）。

    全市场编排：解析 PhoenixA 注册表后按 codes_per_child 分块，每块一个 CHILD，
    长任务有 children N/M 进度且单块失败可隔离。
    """

    STATEMENT_TYPE = "profit_notice"
    CHILD_TASK_CODE = TaskCode.STOCK_ZH_A_PROFIT_NOTICE_CHILD


class StockZHAProfitNoticeChild(BaseFinancialStatementTask):
    """业绩预告分块下载（父任务规划；单独运行时退化为整批一次性下载）。"""

    STATEMENT_TYPE = "profit_notice"
    SDK_METHOD_NAME = "get_profit_notice"

    def _sdk_call(self, info_data, code_list, cache_dir, **sdk_date_kwargs):
        return info_data.get_profit_notice(code_list, local_path=cache_dir, is_local=False, **sdk_date_kwargs)

    def _get_metadata_overrides(self, row):
        def _str(val):
            return '' if pd.isna(val) else str(val).strip()

        return {
            'report_type': _str(row.get('REPORT_TYPE')),
            'statement_code': '',
            'security_name': _str(row.get('SECURITY_NAME')),
            'ann_date': normalize_date_yyyymmdd(_str(row.get('ANN_DATE'))),
            'actual_ann_date': '',
            'comp_type_code': 0,
        }
