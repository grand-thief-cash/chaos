from importlib import import_module

from artemis.engines.task_engine.worker_unit import WorkerUnit
from artemis.engines.task_engine.orchestrator_unit import OrchestratorUnit

from artemis.consts import TaskCode
from artemis.core import registry
from artemis.engines.task_engine.base import BaseTaskUnit
from artemis.engines.task_engine.download.zh import (
    StockZhAHistParent, StockZhAHistChild,
    StockZhAMinuteParent, StockZhAMinuteChild,
    StockZhAKlineParent, StockZhAKlineChild,
    IndexZhAKlineParent, IndexZhAKlineChild,
    StockZhALevel1File,
    StockZHAMktCategoryMairui, StockZHAMarketCategorySWHY,
    StockZHAIndustryWeightSWHY, StockZHAIndustryWeightSWHYChild,
    StockZHAIndustryDailySWHY, StockZHAIndustryDailySWHYChild,
    StockZhABsBalanceParent, StockZhABsBalanceChild,
    StockZhABsDividendParent, StockZhABsDividendChild,
    StockZhABsAdjustFactorParent, StockZhABsAdjustFactorChild,
    StockZHALongHuBang, IndexZhADaily, IndexZhADailyChild,
    IndexZhAOptionQVIX, IndexZhAOptionQVIXChild,
    CFFEXIndexOptionQVIX, CFFEXIndexOptionQVIXChild,
    OptionZhADailyStats, OptionZhADailyStatsChild,
    StockZhAHsgtHist, StockZhAHsgtHistChild, StockZhAMarginSummary,
    StockZhANotice, StockZhANoticeChild,
    StockZhADisclosureSchedule, StockZhADisclosureScheduleChild,
)
from artemis.engines.task_engine.download.zh.stock_zh_a_list import StockZHAList
from artemis.engines.task_engine.download.zh.stock_zh_a_industry_constituent_swhy import StockZHAIndustryConstituentSWHY
from artemis.engines.task_engine.download.zh.stock_zh_a_balance_sheet import StockZHABalanceSheet, StockZHABalanceSheetChild
from artemis.engines.task_engine.download.zh.stock_zh_a_cash_flow import StockZHACashFlow, StockZHACashFlowChild
from artemis.engines.task_engine.download.zh.stock_zh_a_income import StockZHAIncome, StockZHAIncomeChild
from artemis.engines.task_engine.download.zh.stock_zh_a_profit_express import StockZHAProfitExpress, StockZHAProfitExpressChild
from artemis.engines.task_engine.download.zh.stock_zh_a_profit_notice import StockZHAProfitNotice, StockZHAProfitNoticeChild
from artemis.engines.task_engine.download.zh.stock_zh_a_dividend import StockZHADividend, StockZHADividendChild
from artemis.engines.task_engine.download.zh.stock_zh_a_right_issue import StockZHARightIssue, StockZHARightIssueChild
from artemis.engines.task_engine.download.zh.stock_zh_a_equity_structure import StockZHAEquityStructure, StockZHAEquityStructureChild
from artemis.engines.task_engine.download.zh.stock_zh_a_valuation_daily import StockZHAValuationDaily, StockZHAValuationDailyChild
from artemis.engines.task_engine.download.zh.stock_zh_a_earnings_consensus import StockZHAEarningsConsensus, StockZHAEarningsConsensusChild
from artemis.engines.task_engine.download.zh.stock_zh_a_eastmoney_report import (
    EastmoneyResearchReport,
)
from artemis.feature_platform.tasks.feature_compute_task import FeatureComputeTask
from artemis.engines.task_engine.download.us.stock_us_daily import StockUSDaily, StockUSDailyChild
from artemis.engines.task_engine.download.us.stock_us_list import StockUSList
from artemis.engines.task_engine.download.hk.stock_hk_daily import StockHKDaily, StockHKDailyChild
from artemis.engines.task_engine.download.hk.stock_hk_list import StockHKList

GlobalCommodityDaily = import_module(
    "artemis.engines.task_engine.download.global.commodity_daily",
).GlobalCommodityDaily
GlobalCommodityDailyChild = import_module(
    "artemis.engines.task_engine.download.global.commodity_daily",
).GlobalCommodityDailyChild
GlobalFxDaily = import_module(
    "artemis.engines.task_engine.download.global.fx_daily",
).GlobalFxDaily
GlobalFxDailyChild = import_module(
    "artemis.engines.task_engine.download.global.fx_daily",
).GlobalFxDailyChild
GlobalIndexDaily = import_module(
    "artemis.engines.task_engine.download.global.index_daily",
).GlobalIndexDaily
GlobalIndexDailyChild = import_module(
    "artemis.engines.task_engine.download.global.index_daily",
).GlobalIndexDailyChild
GlobalRateDaily = import_module(
    "artemis.engines.task_engine.download.global.rate_daily",
).GlobalRateDaily
GlobalSecurityList = import_module(
    "artemis.engines.task_engine.download.global.security_list",
).GlobalSecurityList
from artemis.engines.task_engine.download.opportunity import (
    OpportunityCommoditySpots,
    OpportunityCommoditySpotsChild,
    OpportunityIndustryIndicators,
    OpportunityIndustryIndicatorsChild,
    OpportunityMacroIndicators,
    OpportunityMacroIndicatorsChild,
    OpportunityUSCapex,
    OpportunityUSCapexChild,
    OpportunityZhFuturesDaily,
    OpportunityZhFuturesDailyChild,
    OpportunityZhFuturesList,
)

__all__ = ['BaseTaskUnit', 'OrchestratorUnit', 'WorkerUnit']

registry.register(
    TaskCode.FEATURE_PLATFORM_COMPUTE,
    module=FeatureComputeTask.__module__,
    class_name=FeatureComputeTask.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_LIST,
    module=StockZHAList.__module__,
    class_name=StockZHAList.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_HIST_PARENT,
    module=StockZhAHistParent.__module__,
    class_name=StockZhAHistParent.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_HIST_CHILD,
    module=StockZhAHistChild.__module__,
    class_name=StockZhAHistChild.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_MINUTE_PARENT,
    module=StockZhAMinuteParent.__module__,
    class_name=StockZhAMinuteParent.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_MINUTE_CHILD,
    module=StockZhAMinuteChild.__module__,
    class_name=StockZhAMinuteChild.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_KLINE_PARENT,
    module=StockZhAKlineParent.__module__,
    class_name=StockZhAKlineParent.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_KLINE_CHILD,
    module=StockZhAKlineChild.__module__,
    class_name=StockZhAKlineChild.__name__,
)

registry.register(
    TaskCode.INDEX_ZH_A_KLINE_PARENT,
    module=IndexZhAKlineParent.__module__,
    class_name=IndexZhAKlineParent.__name__,
)

registry.register(
    TaskCode.INDEX_ZH_A_KLINE_CHILD,
    module=IndexZhAKlineChild.__module__,
    class_name=IndexZhAKlineChild.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_LEVEL1_FILE,
    module=StockZhALevel1File.__module__,
    class_name=StockZhALevel1File.__name__,
)

registry.register(
    TaskCode.INDEX_ZH_A_DAILY,
    module=IndexZhADaily.__module__,
    class_name=IndexZhADaily.__name__,
)

registry.register(
    TaskCode.INDEX_ZH_A_DAILY_CHILD,
    module=IndexZhADailyChild.__module__,
    class_name=IndexZhADailyChild.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_MARGIN_SUMMARY,
    module=StockZhAMarginSummary.__module__,
    class_name=StockZhAMarginSummary.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_HSGT_HIST,
    module=StockZhAHsgtHist.__module__,
    class_name=StockZhAHsgtHist.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_HSGT_HIST_CHILD,
    module=StockZhAHsgtHistChild.__module__,
    class_name=StockZhAHsgtHistChild.__name__,
)

registry.register(
    TaskCode.INDEX_ZH_A_OPTION_QVIX,
    module=IndexZhAOptionQVIX.__module__,
    class_name=IndexZhAOptionQVIX.__name__,
)

registry.register(
    TaskCode.INDEX_ZH_A_OPTION_QVIX_CHILD,
    module=IndexZhAOptionQVIXChild.__module__,
    class_name=IndexZhAOptionQVIXChild.__name__,
)

registry.register(
    TaskCode.CFFEX_INDEX_OPTION_QVIX,
    module=CFFEXIndexOptionQVIX.__module__,
    class_name=CFFEXIndexOptionQVIX.__name__,
)

registry.register(
    TaskCode.CFFEX_INDEX_OPTION_QVIX_CHILD,
    module=CFFEXIndexOptionQVIXChild.__module__,
    class_name=CFFEXIndexOptionQVIXChild.__name__,
)

registry.register(
    TaskCode.OPTION_ZH_A_DAILY_STATS,
    module=OptionZhADailyStats.__module__,
    class_name=OptionZhADailyStats.__name__,
)

registry.register(
    TaskCode.OPTION_ZH_A_DAILY_STATS_CHILD,
    module=OptionZhADailyStatsChild.__module__,
    class_name=OptionZhADailyStatsChild.__name__,
)

registry.register(
    TaskCode.GLOBAL_SECURITY_LIST,
    module=GlobalSecurityList.__module__,
    class_name=GlobalSecurityList.__name__,
)

registry.register(
    TaskCode.GLOBAL_INDEX_DAILY,
    module=GlobalIndexDaily.__module__,
    class_name=GlobalIndexDaily.__name__,
)

registry.register(
    TaskCode.GLOBAL_INDEX_DAILY_CHILD,
    module=GlobalIndexDailyChild.__module__,
    class_name=GlobalIndexDailyChild.__name__,
)

registry.register(
    TaskCode.GLOBAL_RATE_DAILY,
    module=GlobalRateDaily.__module__,
    class_name=GlobalRateDaily.__name__,
)

registry.register(
    TaskCode.GLOBAL_FX_DAILY,
    module=GlobalFxDaily.__module__,
    class_name=GlobalFxDaily.__name__,
)

registry.register(
    TaskCode.GLOBAL_FX_DAILY_CHILD,
    module=GlobalFxDailyChild.__module__,
    class_name=GlobalFxDailyChild.__name__,
)

registry.register(
    TaskCode.GLOBAL_COMMODITY_DAILY,
    module=GlobalCommodityDaily.__module__,
    class_name=GlobalCommodityDaily.__name__,
)

registry.register(
    TaskCode.GLOBAL_COMMODITY_DAILY_CHILD,
    module=GlobalCommodityDailyChild.__module__,
    class_name=GlobalCommodityDailyChild.__name__,
)

registry.register(
    TaskCode.OPPORTUNITY_MACRO_INDICATORS,
    module=OpportunityMacroIndicators.__module__,
    class_name=OpportunityMacroIndicators.__name__,
)

registry.register(
    TaskCode.OPPORTUNITY_MACRO_INDICATORS_CHILD,
    module=OpportunityMacroIndicatorsChild.__module__,
    class_name=OpportunityMacroIndicatorsChild.__name__,
)

registry.register(
    TaskCode.OPPORTUNITY_INDUSTRY_INDICATORS,
    module=OpportunityIndustryIndicators.__module__,
    class_name=OpportunityIndustryIndicators.__name__,
)

registry.register(
    TaskCode.OPPORTUNITY_INDUSTRY_INDICATORS_CHILD,
    module=OpportunityIndustryIndicatorsChild.__module__,
    class_name=OpportunityIndustryIndicatorsChild.__name__,
)

registry.register(
    TaskCode.OPPORTUNITY_COMMODITY_SPOTS,
    module=OpportunityCommoditySpots.__module__,
    class_name=OpportunityCommoditySpots.__name__,
)

registry.register(
    TaskCode.OPPORTUNITY_COMMODITY_SPOTS_CHILD,
    module=OpportunityCommoditySpotsChild.__module__,
    class_name=OpportunityCommoditySpotsChild.__name__,
)

registry.register(
    TaskCode.OPPORTUNITY_ZH_FUTURES_LIST,
    module=OpportunityZhFuturesList.__module__,
    class_name=OpportunityZhFuturesList.__name__,
)

registry.register(
    TaskCode.OPPORTUNITY_ZH_FUTURES_DAILY,
    module=OpportunityZhFuturesDaily.__module__,
    class_name=OpportunityZhFuturesDaily.__name__,
)

registry.register(
    TaskCode.OPPORTUNITY_ZH_FUTURES_DAILY_CHILD,
    module=OpportunityZhFuturesDailyChild.__module__,
    class_name=OpportunityZhFuturesDailyChild.__name__,
)

registry.register(
    TaskCode.OPPORTUNITY_US_CAPEX,
    module=OpportunityUSCapex.__module__,
    class_name=OpportunityUSCapex.__name__,
)

registry.register(
    TaskCode.OPPORTUNITY_US_CAPEX_CHILD,
    module=OpportunityUSCapexChild.__module__,
    class_name=OpportunityUSCapexChild.__name__,
)

registry.register(
    TaskCode.STOCK_US_LIST,
    module=StockUSList.__module__,
    class_name=StockUSList.__name__,
)

registry.register(
    TaskCode.STOCK_US_DAILY,
    module=StockUSDaily.__module__,
    class_name=StockUSDaily.__name__,
)

registry.register(
    TaskCode.STOCK_US_DAILY_CHILD,
    module=StockUSDailyChild.__module__,
    class_name=StockUSDailyChild.__name__,
)

registry.register(
    TaskCode.STOCK_HK_LIST,
    module=StockHKList.__module__,
    class_name=StockHKList.__name__,
)

registry.register(
    TaskCode.STOCK_HK_DAILY,
    module=StockHKDaily.__module__,
    class_name=StockHKDaily.__name__,
)

registry.register(
    TaskCode.STOCK_HK_DAILY_CHILD,
    module=StockHKDailyChild.__module__,
    class_name=StockHKDailyChild.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_NOTICE,
    module=StockZhANotice.__module__,
    class_name=StockZhANotice.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_NOTICE_CHILD,
    module=StockZhANoticeChild.__module__,
    class_name=StockZhANoticeChild.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_DISCLOSURE_SCHEDULE,
    module=StockZhADisclosureSchedule.__module__,
    class_name=StockZhADisclosureSchedule.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_DISCLOSURE_SCHEDULE_CHILD,
    module=StockZhADisclosureScheduleChild.__module__,
    class_name=StockZhADisclosureScheduleChild.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_MKT_CATEGORY_MAIRUI,
    module=StockZHAMktCategoryMairui.__module__,
    class_name=StockZHAMktCategoryMairui.__name__
)

registry.register(
    TaskCode.STOCK_ZH_A_MKT_CATEGORY_SWHY,
    module=StockZHAMarketCategorySWHY.__module__,
    class_name=StockZHAMarketCategorySWHY.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_INDUSTRY_CONSTITUENT_SWHY,
    module=StockZHAIndustryConstituentSWHY.__module__,
    class_name=StockZHAIndustryConstituentSWHY.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_INDUSTRY_WEIGHT_SWHY,
    module=StockZHAIndustryWeightSWHY.__module__,
    class_name=StockZHAIndustryWeightSWHY.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_INDUSTRY_WEIGHT_SWHY_CHILD,
    module=StockZHAIndustryWeightSWHYChild.__module__,
    class_name=StockZHAIndustryWeightSWHYChild.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_INDUSTRY_DAILY_SWHY,
    module=StockZHAIndustryDailySWHY.__module__,
    class_name=StockZHAIndustryDailySWHY.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_INDUSTRY_DAILY_SWHY_CHILD,
    module=StockZHAIndustryDailySWHYChild.__module__,
    class_name=StockZHAIndustryDailySWHYChild.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_BALANCE_SHEET,
    module=StockZHABalanceSheet.__module__,
    class_name=StockZHABalanceSheet.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_BALANCE_SHEET_CHILD,
    module=StockZHABalanceSheetChild.__module__,
    class_name=StockZHABalanceSheetChild.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_CASH_FLOW,
    module=StockZHACashFlow.__module__,
    class_name=StockZHACashFlow.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_CASH_FLOW_CHILD,
    module=StockZHACashFlowChild.__module__,
    class_name=StockZHACashFlowChild.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_INCOME,
    module=StockZHAIncome.__module__,
    class_name=StockZHAIncome.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_INCOME_CHILD,
    module=StockZHAIncomeChild.__module__,
    class_name=StockZHAIncomeChild.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_PROFIT_EXPRESS,
    module=StockZHAProfitExpress.__module__,
    class_name=StockZHAProfitExpress.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_PROFIT_EXPRESS_CHILD,
    module=StockZHAProfitExpressChild.__module__,
    class_name=StockZHAProfitExpressChild.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_PROFIT_NOTICE,
    module=StockZHAProfitNotice.__module__,
    class_name=StockZHAProfitNotice.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_PROFIT_NOTICE_CHILD,
    module=StockZHAProfitNoticeChild.__module__,
    class_name=StockZHAProfitNoticeChild.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_DIVIDEND,
    module=StockZHADividend.__module__,
    class_name=StockZHADividend.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_DIVIDEND_CHILD,
    module=StockZHADividendChild.__module__,
    class_name=StockZHADividendChild.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_RIGHT_ISSUE,
    module=StockZHARightIssue.__module__,
    class_name=StockZHARightIssue.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_RIGHT_ISSUE_CHILD,
    module=StockZHARightIssueChild.__module__,
    class_name=StockZHARightIssueChild.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_EQUITY_STRUCTURE,
    module=StockZHAEquityStructure.__module__,
    class_name=StockZHAEquityStructure.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_EQUITY_STRUCTURE_CHILD,
    module=StockZHAEquityStructureChild.__module__,
    class_name=StockZHAEquityStructureChild.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_VALUATION_DAILY,
    module=StockZHAValuationDaily.__module__,
    class_name=StockZHAValuationDaily.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_VALUATION_DAILY_CHILD,
    module=StockZHAValuationDailyChild.__module__,
    class_name=StockZHAValuationDailyChild.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_EARNINGS_CONSENSUS,
    module=StockZHAEarningsConsensus.__module__,
    class_name=StockZHAEarningsConsensus.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_EARNINGS_CONSENSUS_CHILD,
    module=StockZHAEarningsConsensusChild.__module__,
    class_name=StockZHAEarningsConsensusChild.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_LONG_HU_BANG,
    module=StockZHALongHuBang.__module__,
    class_name=StockZHALongHuBang.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_BS_BALANCE_PARENT,
    module=StockZhABsBalanceParent.__module__,
    class_name=StockZhABsBalanceParent.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_BS_BALANCE_CHILD,
    module=StockZhABsBalanceChild.__module__,
    class_name=StockZhABsBalanceChild.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_BS_DIVIDEND_PARENT,
    module=StockZhABsDividendParent.__module__,
    class_name=StockZhABsDividendParent.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_BS_DIVIDEND_CHILD,
    module=StockZhABsDividendChild.__module__,
    class_name=StockZhABsDividendChild.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_BS_ADJUST_FACTOR_PARENT,
    module=StockZhABsAdjustFactorParent.__module__,
    class_name=StockZhABsAdjustFactorParent.__name__,
)

registry.register(
    TaskCode.STOCK_ZH_A_BS_ADJUST_FACTOR_CHILD,
    module=StockZhABsAdjustFactorChild.__module__,
    class_name=StockZhABsAdjustFactorChild.__name__,
)

registry.register(
    TaskCode.EASTMONEY_RESEARCH_REPORT,
    module=EastmoneyResearchReport.__module__,
    class_name=EastmoneyResearchReport.__name__,
)

from artemis.engines.task_engine.download.macro_risk import MacroRiskRefresh
registry.register(TaskCode.MACRO_RISK_REFRESH,module=MacroRiskRefresh.__module__,class_name=MacroRiskRefresh.__name__)

from artemis.engines.task_engine.download.cpi_release import CPIReleaseRefresh
registry.register(TaskCode.CPI_RELEASE_REFRESH,module=CPIReleaseRefresh.__module__,class_name=CPIReleaseRefresh.__name__)

from artemis.engines.task_engine.download.employment_release import EmploymentReleaseRefresh
registry.register(TaskCode.EMPLOYMENT_RELEASE_REFRESH,module=EmploymentReleaseRefresh.__module__,class_name=EmploymentReleaseRefresh.__name__)

from artemis.engines.task_engine.download.us_risk import USRiskRefresh
registry.register(TaskCode.US_RISK_REFRESH,module=USRiskRefresh.__module__,class_name=USRiskRefresh.__name__)

from artemis.engines.task_engine.download.fed_policy import FOMCReleaseRefresh
registry.register(TaskCode.FOMC_RELEASE_REFRESH,module=FOMCReleaseRefresh.__module__,class_name=FOMCReleaseRefresh.__name__)
