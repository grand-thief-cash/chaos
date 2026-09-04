from artemis.consts import TaskCode
from artemis.engines.task_engine.download.zh.base_corporate_action import (
    BaseCorporateActionParent,
    BaseCorporateActionTask,
)


class StockZHADividend(BaseCorporateActionParent):
    """下载沪深A股分红数据（来源：AmazingData InfoData get_dividend）。

    全市场编排：解析 PhoenixA 注册表后按 codes_per_child 分块，每块一个 CHILD，
    长任务有 children N/M 进度且单块失败可隔离。
    支持增量下载参数（ctx.params）：
      - symbols: list[str]  — 指定证券代码
      - begin_date: int / end_date: int — 公告日期范围
      - codes_per_child / child_timeout_seconds — 分块配置
    """

    ACTION_TYPE = "dividend"
    CHILD_TASK_CODE = TaskCode.STOCK_ZH_A_DIVIDEND_CHILD


class StockZHADividendChild(BaseCorporateActionTask):
    """分红数据分块下载（父任务规划；单独运行时退化为整批一次性下载）。"""

    ACTION_TYPE = "dividend"
    REPORT_PERIOD_FIELD = "REPORT_PERIOD"
    PROGRESS_FIELD = "DIV_PROGRESS"

    def _sdk_call(self, info_data, code_list, cache_dir, **sdk_date_kwargs):
        return info_data.get_dividend(code_list, local_path=cache_dir, is_local=False, **sdk_date_kwargs)
