from artemis.consts import TaskCode
from artemis.engines.task_engine.download.zh.base_financial_statement import (
    BaseFinancialStatementParent,
    BaseFinancialStatementTask,
)


class StockZHABalanceSheet(BaseFinancialStatementParent):
    """下载沪深A股资产负债表数据（来源：AmazingData InfoData get_balance_sheet）。

    全市场编排：解析 PhoenixA 注册表后按 codes_per_child 分块，每块一个 CHILD，
    长任务有 children N/M 进度且单块失败可隔离。
    支持增量下载参数（ctx.params）：
      - symbols: list[str]  — 指定证券代码（如 ['000001', '600519'] 或 ['000001.SZ']）
      - begin_date: int      — 报告期起始（如 20240101）
      - end_date: int        — 报告期结束
      - codes_per_child / child_timeout_seconds — 分块配置
    """

    STATEMENT_TYPE = "balance_sheet"
    CHILD_TASK_CODE = TaskCode.STOCK_ZH_A_BALANCE_SHEET_CHILD


class StockZHABalanceSheetChild(BaseFinancialStatementTask):
    """资产负债表分块下载（父任务规划；单独运行时退化为整批一次性下载）。"""

    STATEMENT_TYPE = "balance_sheet"
    SDK_METHOD_NAME = "get_balance_sheet"

    def _sdk_call(self, info_data, code_list, cache_dir, **sdk_date_kwargs):
        return info_data.get_balance_sheet(code_list, local_path=cache_dir, is_local=False, **sdk_date_kwargs)
