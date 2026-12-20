# Workbench 美股研判 · 数据与验收

## 运行边界

本版复用 Artemis 的 us_risk_daily_history（scope=recent）及 PhoenixA 的 ods.us_risk_observation，不增加表或任务。先执行 0028_us_high_yield_spread.sql 并更新 PhoenixA，再更新 Artemis、Aegis 和 Cthulhu。部署前确认 23 号来源未被其他数据源占用。可选来源均默认关闭，停用时移除对应开关。只供个人内部研究，禁止对外分发或把受限原值发送给模型。

- 信用使用 [FRED API](https://fred.stlouisfed.org/docs/api/fred/series_observations.html) 的 [ICE BofA US High Yield Index Option-Adjusted Spread](https://fred.stlouisfed.org/series/BAMLH0A0HYM2)。单位为百分数。核准个人用途后在 Artemis 运行环境设置 ARTEMIS_HY_INTERNAL_USE=1 和 FRED_API_KEY。按历史轮询取近 550 自然日，周末不推进解除，信用状态与系统事件许可分开。
- ETF 使用 [Tiingo EOD](https://www.tiingo.com/documentation/end-of-day)。先核对 [免费套餐](https://www.tiingo.com/pricing) 和 [使用限制](https://www.tiingo.com/documentation/general)，通过服务环境注入 TIINGO_API_TOKEN。仅在确认个人使用和免费额度后设置 ARTEMIS_TIINGO_PERSONAL=pilot。试点为 SPY、RSP、XLK。核对正常交易日、除息、拆股、提前收盘和延迟更新后再考虑 pool。尚无真实样本验证，不要启用全池。
- 纽约工作日 20 点至午夜由现有轮询触发，缓存当日尝试标识，首次取 440 天。写入成功后记检查点，之后重叠 7 天检查更正。Redis 不可用时进程重启会丢失本地检查点。缺字段不补零。HTTP 429 暂停一天，401、402、403 暂停并检查授权，核实后由运维清除 artemis:cpi:v1:tiingo:permission-stop 并重启相关进程。不要把密钥写进任务参数、日志或仓库。
- 监管和市场事件复用现有美联储声明采集与上下界配对规则。公司、交易所中断、完整成分、权重、盈利预期及账户未通过覆盖验收。任何一项缺失均不能从价格或 ETF 推断。

## 验收

GET /api/v1/research/us/benchmark 严格要求 2016-12-19 至 2026-12-15 连续收盘。两组实验使用修订日线，不代表当时已知。72 只读核对得到 12 次突破，2,476 个可评估日中原条件 122、十日首破 167、合并 200、新增 78、三日成立 36、提前 1 日 11 次、提前 2 日 5 次。142 缺历史时应返回缺口。

POST /api/v1/research/us/etf-preview 仅处理经本人确认许可的单版本 CSV，字段见同目录 us-market-capabilities.md。输入不会写入正式行情或历史报告。文件与历史快照分别展示。合成测试验证 100 日可计算中期、SEC50 和 RS60，缺任一行业时停止全池排名。真实来源和历史覆盖需独立验收。
