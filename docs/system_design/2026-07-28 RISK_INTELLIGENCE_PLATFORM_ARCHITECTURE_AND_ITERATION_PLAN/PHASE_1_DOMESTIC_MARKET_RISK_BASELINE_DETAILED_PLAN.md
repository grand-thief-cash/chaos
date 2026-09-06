# Phase 1：国内 A 股市场风险基线详细实施计划

> 状态：IMPLEMENTING
> 日期：2026-09-05
> 对应总设计：`2026-07-28 RISK_INTELLIGENCE_PLATFORM_ARCHITECTURE_AND_ITERATION_PLAN.md`
> 首个竖向切片：`POST_CLOSE` 国内市场规则基线与 Cthulhu Workbench 风控页

## 1. 目标与阶段边界

Phase 1 建立不依赖全球数据、LLM 和机器学习的国内市场日频风险基线。完整阶段支持 `PRE_OPEN`、`POST_CLOSE` 和 `1d/5d/20d/60d` 四个期限，输出可解释、可追溯、可降级的风险事实。

本阶段允许输出：

- 规则严重度、风险等级和各风险分量；
- 趋势、广度、波动、流动性、相关性和集中度驱动；
- 数据截止时间、质量、置信度和版本血缘；
- 历史风险时间线和 Episode。

本阶段明确不输出：

- 买卖、仓位、目标价、止盈止损或订单；
- 个股、行业、全球冲击或组合风险；
- 机器学习概率；
- 回测收益和策略绩效。

历史回放仅用于风险规则审计和 Episode 验收，不建设交易回测。本轮首个切片不实现历史回放。

## 2. 分阶段交付

### Slice 1：可运行的盘后竖向链路

- 新建独立 Aegis 服务；
- 通过 PhoenixA 只读 GET API 获取七个核心指数历史；
- 生成四期限规则严重度、六个解释分量、Top Drivers、质量和血缘；
- Cthulhu Workbench 新增“风险智能 / 国内市场风险”；
- 142 的 Aegis 可切换到生产 PhoenixA 查询源，只读验证全量历史；
- 不持久化结果，不创建调度任务，结果标记为指数代理基线。

### Slice 2：全 A 股广度与版本化结果

- PhoenixA 增加专用只读市场聚合查询，返回 PIT 股票池覆盖、涨跌家数、MA20/MA60、创新高低、成交额、离散度和相关性；
- Artemis Feature Platform 增加经过评审的 `market` 主体和版本化 Feature；
- PhoenixA 增加 Risk Assessment、Driver、Episode 和 Lineage 的逻辑存储/API；
- Aegis 计算结果写入开发 PhoenixA，输入仍可来自生产只读源；
- 同一输入快照和规则版本可重现相同结果。

### Slice 3：盘前、历史时间线和 Episode

- 明确交易日历与亚洲/国内数据可用时间；
- `PRE_OPEN` 只使用上一交易日收盘数据；
- Cronjob 编排盘前、盘后 Feature 与 Assessment；
- Cthulhu 增加历史时间线、Episode 和版本页；
- 完成 Phase 1 验收报告。

## 3. 服务边界

```text
production PhoenixA GET API ──只读──┐
                                   ▼
                              Aegis on 142
                                   │
                                   ├── GET latest assessment
                                   ▼
                         Cthulhu Workbench Risk

development PhoenixA ──未来 Slice 2 才接收版本化结果
```

Aegis 不直接连接 PostgreSQL。PhoenixA 仍是数据和结果的唯一网关。Cthulhu 不计算权威风险，只呈现 Aegis 契约。

## 4. 开发读取生产数据的只读边界

142 使用独立的 `input_phoenixa` 配置，不替换任何开发环境主数据源：

- `config-home.yaml` 的输入端可指向生产 PhoenixA；
- Aegis 只实现 GET/HEAD 传输，不提供任意 HTTP 方法或通用请求出口；
- 配置必须显式声明 `read_only: true`，否则 Aegis 启动失败；
- Slice 1 没有任何结果写入客户端、DAO 或数据库驱动；
- Cthulhu 只访问 142 上的 Aegis，不直接访问生产 PhoenixA；
- 生产 Aegis 使用生产内部 PhoenixA 作为输入，但沿用相同查询接口。

应用层只读可以保证本轮代码不会写生产。上线前仍应为跨环境读取增加生产侧网络白名单或只读 PhoenixA 网关，仅允许 142 访问 GET 路由；不能把生产管理员数据库凭据交给开发服务。

## 5. 主体、时间与状态

首版主体固定为：

```text
subject_type = market
subject_id   = CN_A
```

快照状态：

- `VALID`：所有核心输入完整、足够新鲜，且完整股票广度已启用；
- `DEGRADED`：仍能形成有证据的判断，但使用指数广度代理、部分指数历史不足或个别分量缺失；
- `UNKNOWN`：主基准不存在、有效历史不足或无法形成最低判断；
- `INVALID`：输入违反数值/时间契约或计算结果不合法。

Slice 1 仅接受 `POST_CLOSE`。请求日期是查询上界，真正的 `as_of_date` 取主基准在该日期或之前的最后交易日；周末不会伪装成交易日。

## 6. 核心指数与输入

| 交易所 | 代码 | 名称 | 用途 |
|---|---|---|---|
| SH | `000300` | 沪深300 | 主基准 |
| SH | `000001` | 上证指数 | 上海市场代理 |
| SH | `000905` | 中证500 | 中盘代理 |
| SH | `000852` | 中证1000 | 小盘代理 |
| SZ | `399001` | 深证成指 | 深市代理 |
| SZ | `399006` | 创业板指 | 成长代理 |
| SH | `000688` | 科创50 | 科技成长代理 |

证券使用 `(exchange, symbol)` 解析，数据库 `security_id` 只作为本次输入血缘，不写死在代码中。

Slice 1 输入 Feature：

- 各指数 1/5/20/60 日收益；
- MA20/MA60 距离；
- 5/20/60 日实现波动率与短长比；
- 20/60 日回撤；
- 核心指数上涨比例和均线上方比例；
- 核心指数横截面离散度；
- 20 日普通/下行相关性；
- 成交额相对 20 日中位数；
- 大盘/小盘和成长/宽基分化。

股票级广度在 Slice 2 引入。Slice 1 必须返回 `breadth_scope=CORE_INDEX_PROXY` 并降级，不能把七个指数代理伪装成全市场广度。

## 7. 规则基线

每个期限独立计算六个 `0..100` 严重度分量：

1. `TREND_DRAWDOWN`：期限收益、均线距离和窗口回撤；
2. `BREADTH`：核心指数上涨比例和均线上方比例；
3. `VOLATILITY`：实现波动率、短长比和波动加速；
4. `LIQUIDITY`：主基准成交额相对历史中位数，并结合负收益压力；
5. `CORRELATION`：普通/下行相关性和下跌环境；
6. `CONCENTRATION`：指数间离散度、大小盘和成长风格分化。

聚合严重度是可解释的加权规则结果，不是概率：

```text
aggregate = 30% trend + 20% breadth + 20% volatility
          + 10% liquidity + 10% correlation + 10% concentration
```

风险等级初始门槛：

| 严重度 | 等级 |
|---:|---|
| `< 25` | `LOW` |
| `25..44.99` | `MODERATE` |
| `45..64.99` | `HIGH` |
| `>= 65` | `CRITICAL` |

这些是 `domestic-market-rules-v0.1.0` 的规则门槛，不宣称经过概率校准。任何调参必须升级规则版本。

## 8. API 契约

```http
GET /api/v1/risk/domestic-market/assessments/latest
    ?snapshot_type=POST_CLOSE
    &as_of_date=2026-09-02
```

关键响应字段：

- 主体、快照、`as_of_time` 和 `data_cutoff_time`；
- `status`、`risk_level`、`severity_score` 和“非概率”说明；
- 四个 `horizons`，每项包含独立的分量和驱动；
- `data_quality`，包含覆盖、历史点数、陈旧输入和降级原因；
- `lineage`，包含引擎、规则、输入服务、证券 ID 和输入摘要；
- `disclaimer`，明确不构成交易建议。

错误契约：

- 不支持的快照类型返回 `422`；
- 输入服务不可用返回 `503`，不得返回绿色默认值；
- 主基准或历史不足返回 `200 + UNKNOWN`，使业务状态与网络失败可区分。

## 9. 测试与验收

Slice 1 必须满足：

- 相同 bars、日期和规则版本输出完全一致；
- 四期限不是复制值；
- 下跌、高波动合成样本的风险高于稳定上涨样本；
- 主基准缺失或历史不足输出 `UNKNOWN`；
- 部分指数缺失或股票广度未接入输出 `DEGRADED`；
- 返回体不包含买卖、仓位、目标价或概率；
- PhoenixA 输入客户端没有 POST/PUT/PATCH/DELETE 能力；
- 真实生产只读输入可生成一份盘后结果；
- Cthulhu development-home 构建通过并能显示四期限、分量、驱动、质量和血缘。

Phase 1 完整验收仍以总设计 8.7 为准；Slice 1 通过不等于 Phase 1 已验收，也不允许直接进入 Phase 2。

## 10. 运维与回滚

- Aegis 使用独立端口和配置，不改动 Artemis、Atlas 或 PhoenixA 的现有启动参数；
- 生产输入不可用时 Aegis 返回 `503/UNKNOWN`，Cthulhu 显示错误，不沿用旧绿色结果；
- 规则版本随响应返回，发布失败可回滚 Aegis 镜像；
- Slice 1 无数据库迁移，回滚只需停止 Aegis 并移除 Cthulhu 风控路由；
- 日志不得记录认证头、完整上游响应或未来可能加入的生产凭据。
