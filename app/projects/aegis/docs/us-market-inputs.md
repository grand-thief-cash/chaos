# Workbench 美股研判 · 数据与验收

## 运行边界

本版复用 Artemis 的 us_risk_daily_history（scope=recent）及 PhoenixA 的 ods.us_risk_observation，不增加表或任务。先执行 0028_us_high_yield_spread.sql 并更新 PhoenixA，再更新 Artemis、Aegis 和 Cthulhu。部署前确认 23 号来源未被其他数据源占用。可选来源均默认关闭，停用时移除对应开关。只供个人内部研究，禁止对外分发或把受限原值发送给模型。

- 信用使用 [FRED API](https://fred.stlouisfed.org/docs/api/fred/series_observations.html) 的 [ICE BofA US High Yield Index Option-Adjusted Spread](https://fred.stlouisfed.org/series/BAMLH0A0HYM2)。单位为百分数。核准个人用途后在 Artemis 运行环境设置 ARTEMIS_HY_INTERNAL_USE=1 和 FRED_API_KEY。按历史轮询取近 550 自然日，周末不推进解除，信用状态与系统事件许可分开。
- ETF 使用 [Tiingo EOD](https://www.tiingo.com/documentation/end-of-day)。先核对 [免费套餐](https://www.tiingo.com/pricing) 和 [使用限制](https://www.tiingo.com/documentation/general)，通过服务环境注入 TIINGO_API_TOKEN。仅在确认个人使用和免费额度后设置 ARTEMIS_TIINGO_PERSONAL=pilot。试点为 SPY、RSP、XLK。核对正常交易日、除息、拆股、提前收盘和延迟更新后再考虑 pool。开发环境已验证 15 只 ETF，生产环境仍须独立配置和核验。
- 纽约工作日 20 点至午夜由现有轮询触发，次日上午 10 点前允许补取上一工作日（仅前一自然日），缓存当日尝试标识，首次取 440 天。写入成功后记检查点，之后重叠 7 天检查更正。Redis 不可用时进程重启会丢失本地检查点。缺字段不补零。HTTP 429 暂停一天，401、402、403 暂停并检查授权，核实后由运维清除 artemis:cpi:v1:tiingo:permission-stop 并重启相关进程。不要把密钥写进任务参数、日志或仓库。
- 监管和市场事件复用现有美联储声明采集与上下界配对规则。公司、交易所中断、完整成分、权重、盈利预期及账户未通过覆盖验收。任何一项缺失均不能从价格或 ETF 推断。

## 验收

GET /api/v1/research/us/benchmark 严格要求 2016-12-19 至 2026-12-15 连续收盘。两组实验使用修订日线，不代表当时已知。72 只读核对得到 12 次突破，2,476 个可评估日中原条件 122、十日首破 167、合并 200、新增 78、三日成立 36、提前 1 日 11 次、提前 2 日 5 次。142 缺历史时应返回缺口。

POST /api/v1/research/us/etf-preview 仅处理经本人确认许可的单版本 CSV，字段见同目录 us-market-capabilities.md。输入不会写入正式行情或历史报告。文件与历史快照分别展示。合成测试验证 100 日可计算中期、SEC50 和 RS60，缺任一行业时停止全池排名。真实来源和历史覆盖需独立验收。

## 开发环境核对

142 支持使用服务用户的 ~/.config/chaos/us-research/api.json，文件必须仅限本人读取。使用与环境变量同名的字符串字段，环境变量优先。密钥、下载内容均不纳入版本控制。个人免费档应独立核对用量和授权，不将其用于对外服务。HY 暂停键为 artemis:cpi:v1:hy:permission-stop。

本次在开发库验证 ETF 15 × 304 个交易日，含真实分配和五只基金的拆股记录。信用源返回 395 条，按股票交易日对齐后 378 条。首批写入与重复提交分别新增 4955 和 0 条。数据取得时刻晚于历史初报与归档，只有后续修订可见。历史技术窗口不能替代当时已知的事件或成分。

工作台的人工复核记录保存在当前浏览器，导出 JSON 包含全部版本。没有跨端同步和服务端备份。撤回与更正单列。完整成分名单、权重与历史盈利尚未核对，不生成正式 B/T 组合或账户交易动作。历史价格标签只用于事后质量核查。

## 个人试运行与公告复核

- Artemis 可在同一私有配置中启用 ARTEMIS_SEC_WATCH=pilot，设置 SEC_CONTACT 为可联系的邮箱。仅使用 [SEC submissions](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) 和对应目录。每次请求间隔至少 0.6 秒，遇到 403 或 429 停止本轮，缺项不算成功。每轮只取 PFE、MSFT、AAPL、JPM、WMT 各自最近一份含 2.02 的 8-K 或修订。目录以 EX-99.1 为主，重复附件一天内复用。无完整历史、撤回或盘中保证。正文不落盘，原网页变化后只能核对定位、摘要值和散列。
- 开发环境同一服务用户下，Artemis 写入 ~/.local/share/chaos/us-research/sec。Aegis 设置 AEGIS_US_LOCAL_TRIAL=1 并启用既有日线工作循环，在相邻 reports 目录按交易日保留初报、归档及内容不同的修订。关闭试运行开关可停止写入及读取。跨容器默认不可见。现有 MinIO 工具独立使用，尚未启用生产自动写入。
- GET /api/v1/research/us/trial 仅返回最近 12 小时的公告检查和 20 个交易日的实际快照覆盖。GET /api/v1/research/us/snapshot?session=2026-12-18&edition=archive 用于校验并读取封存内容。report 路径仍为重算。工作循环按最近收盘日执行，错过整日或更长停机不会伪造历史记录。许可限个人内部，勿开放至公网。
- 2026-12-20 在开发机核对 5 个附件和[辉瑞历史例](https://www.sec.gov/Archives/edgar/data/78003/000007800324000155/pfe-6302024xex99.htm)。原文第 3 表第 3–4 行营收区间中点增加 1.0 十亿美元，第 12–13 行调整后摊薄 EPS 增加 0.30 美元。指引变化只能作为待核候选，不能代替一致预期。登记时人工确认披露时刻、摘要、原文位置及权限。

## PRD 4.2 分阶段验收边界

| 批次 | 已核对 | 尚欠 |
|---|---|---|
| 0 | 交易日历、行情和信用试取、配额保护、CSV 预览、政策与业绩附件 | 线上持续到达与许可复查 |
| 1 | 三周期、动能、固定实验、价格差异、证据与人工复核 | 完整事件版本联动与告警复核 |
| 2 | 15 只 ETF、市价与公司行动、日总回报、行业参与与领先、数据缺口 | 连续 20 个真实交易日的时效、核心字段、公告和操作耗时 |
| 3 | 信用状态、五家公司公告、定向区间提取 | 广泛宏观及公司覆盖、竞争解释、正式纠错传播 |
| 4 | 价格提醒比较、成熟窗口、事后摆动与回调观察 | 完整策略、影子组合和文本贡献 |
| 5 | 成分缺失时仅保留价格与 ETF 证据 | 有效期成分、退市证券、行业映射、覆盖门槛与全套组合验证 |
| 6 | 开发机复用任务、留档只写一次及本地回读 | 生产隔离授权、备份恢复、版本双算、长期质量报告 |

本地核对不能用于宣告日用版通过。缺少实际账户及授权时不生成交易许可。

## 独立观察实验

- 仅在标的连续总回报序列上重放 60 日突破，冻结第一次严格越过的前 60 日高点，以总回报序列点位显示。守住三天时仅检查一次行业参与、等权与自身中期。回到线或以下结束该轮。后续 5、20、60 个交易日缺值表示尚无结果。开发样本 15 只 ETF 共 43 次尝试，含失败和已结束。回放会随数据版本变化，不能当作当日实际提示或策略业绩。
- 14.12 例一采用固定试验规则 SEC50_EW20_10D_V1。在 SPX 中期向上、SEC50 前日不低于 9 而当日不高于 6、EW20 不高于 −2 pp 的归档中记录观察。仅采用纽约当日写入的归档数据，20 日列表内按 D+6 至 D+10 评价，缺字段给出证据不足。补建不能充当锁定样本。
- 14.12 例二采用本地登记的三家同行和 60 个自然日。同一范围、是否为独立原文和措辞仍由本人核实，系统检查不同原文路径、时点和定位。未披露不推断稳定。
- 已核对 [pitindex 0.2.1](https://pypi.org/project/pitindex/0.2.1/) 发行包元数据。名单截止 2026-07-13，503 条，变更表 1026 行。代码开源不能直接证明所有上游数据可保存，且部分历史行只有交易代码，不能证明证券身份连续。仅作来源评估，未启用。另有 [SEC N-PORT](https://www.sec.gov/data-research/sec-markets-data/form-n-port-data-sets) 可校验基金月度持仓，不能以此推定每日指数成分。

## Nasdaq Trader 停牌候选

在开发机启用 ARTEMIS_NASDAQ_HALTS=pilot，复用 us_risk_daily_history 的 recent 刷新。订阅 [Nasdaq Trader 停牌 RSS](https://www.nasdaqtrader.com/Trader.aspx?id=TradeHaltRSS)，[代码表](https://www.nasdaqtrader.com/Trader.aspx?id=TradeHaltCodes)用于区分 MWC0、MWC1–3 和 MWCQ。五分钟以内不重复请求，遇到访问限制暂停一天。仅在 ~/.local/share/chaos/us-research/halts 保存摘要。跨容器应单独向 Artemis 挂载可写目录、向 Aegis 挂载只读目录。未配置或超过两小时则显示缺口。

按原轮询频率可能漏掉中间事件，开发环境六小时采样尤其如此。未见代码不能推断市场正常。事件审核规则仅作离线测试，未指定审批人与适用规则，未自动冻结或解除。证券级事件不作为全市场事件，恢复必须核对运营方、时间先后、人工结论和其他限制。
