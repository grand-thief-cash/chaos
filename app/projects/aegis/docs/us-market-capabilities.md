# 美股研判 · 数据到达检查

入口为 Workbench → 美股研判，路径 `/workbench/us-market`。本阶段只读，未启用自动对外采集、报告发布、推送或交易。142 用于验证功能。数据覆盖与延迟必须在 72 用生产来源核对，开发页面上的统计不能作为正式验收。

## 如何读这张表

`GET /api/v1/research/us/capabilities?days=20` 接受 1 至 20 个已收盘的 NYSE 交易日，可用带时区的 `as_of` 指定历史检查时刻。接口绑定 Aegis 当前配置的 PhoenixA，调用者不能选择服务器。新页面只查已有记录，刷新不运行采集任务。

- 报价要求来源钟在收盘到初报之间，且初报截止前已经看见并入库。按来源时刻选最后一条，迟到的报价只解释缺口。按两位小数与首次可用日线比较，一致也不自动成为正式日线。
- SPX、VIX 日线按美东 20:30 的归档截止统计。提前收市只改变初报时间。当天尚未截止时不进入按时率的分母。可用时间取首次看见、实际入库和存在的来源时刻中最晚者。没有精确公布时间的日线只用于检查系统到达时间。
- 截止后补到记为迟到。到检查时仍没有记录记为未到。限流、异常或分页不全返回未知计数，不能解释为 0。VIX 只列可见的主市场交易日，最多往前额外检查五个交易日。
- 当前测的是来源是否按时到达。尚未测量日报出报率、总回报覆盖或可执行策略。

## 来源登记与接入边界

本次检查日期 2026-12-20。外部调用预算为零。已有记录可通过本地业务接口做时效检查。下表公开入口仅用于核对来源，未核准的自动下载、存储、模型处理、展示原值或再分发均保持关闭。未登记免费账户、未调用付费服务。

| 对象 | 入口与范围 | 状态和下一步 |
|---|---|---|
| SPX | PhoenixA 腾讯 .INX 报价，FRED SP500 日线 | 检查收盘后报价与日线首笔到达，策略确认另行审核 |
| VIX | PhoenixA Cboe VIX 日线 | 与 FRED VIXCLS 分开，缺值禁止拿其他来源自动替代 |
| SPY、RSP、XLK | [SPY](https://www.ssga.com/us/en/intermediary/etfs/state-street-spdr-sp-500-etf-trust-spy) · [RSP](https://www.invesco.com/us/en/financial-products/etfs/invesco-sp-500-equal-weight-etf.html) · [XLK](https://www.ssga.com/us/en/intermediary/etfs/state-street-technology-select-sector-spdr-etf-xlk) | 已核对产品入口。仍需核实市价收盘、分配、拆股及历史使用范围，不能把净值或买卖中点当作收盘 |
| 其余候选 | QQQ、IWM、XLB、XLC、XLE、XLF、XLI、XLP、XLRE、XLU、XLV、XLY | 总回报未接入。行业 11 只未全部合格前不发布全池排序 |
| HY | [BAMLH0A0HYM2](https://fred.stlouisfed.org/series/BAMLH0A0HYM2) | 正式研究序列未接入，信用审核待核 |
| 政策 | [Fed 2024-09-18 声明](https://www.federalreserve.gov/newsevents/pressreleases/monetary20240918a.htm) | 人工核对政策决定段，目标区间两端和资产负债表措施分列 |
| 公司 | [Pfizer 业绩附件](https://www.sec.gov/Archives/edgar/data/78003/000007800324000155/pfe-6302024xex99.htm) | CIK 78003，accession 0000078003-24-000155。核对指引表，区分收入与调整后 EPS |
| 市场运行 | [NYSE 运行历史](https://www.nyse.com/market-status/history) | 候选入口，尚未自动监测 |

## 离线 ETF 文件预检

在 Aegis 项目目录运行。工具只检查显式选定的本地文件，不访问网络，不写数据库。参数指定已核准的来源定位与许可标识，只校验一致性，不能代替授权审查。使用单一文件版本、UTF-8 和以下固定表头。下列为合成测试记录。

```csv
session,symbol,currency,price_type,close,split_factor,cash_per_new_share,source,version,obtained_at,license_id
2026-11-25,SPY,USD,RAW_CLOSE,100,1,0,fixture,v1,2026-11-25T22:00:00Z,local
2026-11-27,SPY,USD,RAW_CLOSE,50,2,0,fixture,v1,2026-11-27T18:01:00Z,local
```

```sh
PYTHONPATH=. ../../../venv/bin/python tools/verify_us_etf_input.py sample.csv --source fixture --license-id local
```

拆股因子为一份原份额折合的新份额数。无拆股明确填 1，无分配明确填 0。缺项留空并标记不可比。未知公司行动、上个交易日断档或异源版本不能补零。冲突重复、未来取得、非交易日和已复权价格会拒绝整份文件。输出仅是逐日检查和可比因子，不用于业务指标或回测。真实导入须另建受控存储、版本、隔离和审计流程。
