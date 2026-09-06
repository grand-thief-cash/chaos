# 市场风险输入聚合 API

## 用途

PhoenixA 为 Aegis 提供一次性、只读的市场横截面聚合，避免调用方按证券逐个查询行情。该接口只返回客观输入与质量信息，不计算最终风险等级，也不产生写入副作用。

## 沪深 A 股日频聚合

```http
GET /api/v2/market-risk-inputs/zh-a/daily?as_of_date=2026-09-04&lookback_days=120
```

参数：

- `as_of_date`：可选，`YYYY-MM-DD`。实际截止日取不晚于该日期的最新可用交易日；省略时不晚于数据库当前日期。
- `lookback_days`：可选，返回的交易日数量，默认 `120`，范围 `1..500`。

固定数据边界：

- `asset_type=stock`、`market=zh_a`；
- 仅 `exchange IN (SH, SZ)`，明确排除北交所；
- 历史证券池按 `list_date <= trade_date <= delist_date` 判断，避免用当前 `status` 反推历史状态；
- 物理输入表为 `ods.bars_stock_zh_a_daily_nf`；
- 方法版本为 `zh-a-market-breadth-v0.1.0`。

## 输出指标

每个交易日返回：

- PIT 应有证券数、实际有行情证券数、覆盖率；
- 上涨、下跌、平盘家数和上涨比例；
- MA20、MA60 可计算证券数及站上均线比例；
- 20 日创新高、创新低家数及比例；
- 全市场成交额；
- 个股收益中位数与横截面离散度；
- 个股对当日等权市场收益的 20 日相关系数均值，以及可计算证券数。

所有比例和收益均使用小数形式，例如 `0.52` 表示 `52%`。

## 缓存语义

聚合结果以 `methodology_version + requested as_of_date + lookback_days` 为键在 Redis 中缓存 3 天。Redis 只用于加速结果读取，PostgreSQL 始终是权威数据源；Redis 不可用或读写失败时接口自动回源数据库。`cached` 表示本次是否命中，`cache_ttl_seconds` 给出配置 TTL。Aegis 总是传入请求日期，因此新交易日使用新键，不会被前一日结果锁住；显式日期查询、不同窗口和不同方法版本也不会共享结果。

## 质量语义

每行携带 `quality_status` 和 `quality_warnings`：

- `VALID`：行情覆盖率至少 85%，MA20、MA60 和相关性可计算覆盖率至少 70%；
- `DEGRADED`：仍返回观测值，但至少一个覆盖门槛未达到；
- `UNKNOWN`：没有可用证券池或行情。

Aegis 只有在聚合行与指数评估日对齐且状态为 `VALID` 时才使用全市场宽度。端点缺失、日期滞后或质量降级时，Aegis 必须显式退回 `CORE_INDEX_PROXY`，不能把部分样本标记为全市场。

## 响应外壳

```json
{
  "data": {
    "market": "zh_a",
    "asset_type": "stock",
    "exchanges": ["SH", "SZ"],
    "as_of_date": "2026-09-04",
    "lookback_days": 120,
    "breadth_scope": "FULL_SH_SZ_STOCK_UNIVERSE",
    "methodology_version": "zh-a-market-breadth-v0.1.0",
    "source_table": "ods.bars_stock_zh_a_daily_nf",
    "correlation_method": "MEAN_STOCK_TO_EQUAL_WEIGHT_MARKET_CORRELATION_20D",
    "cached": false,
    "cache_ttl_seconds": 259200,
    "rows": []
  }
}
```
