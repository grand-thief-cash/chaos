# Hermes 周期机会与风险研究 V1

## 目标与边界

以周期变化发现机会，并逐步验证可能的入场窗口。风险研究用于识别失效条件和机会约束。
不能把数据不足解释为没有机会，不能把产业改善、公司优秀、价格便宜、当前适合入场混为一谈。
研究只形成观察与验证条件，不执行交易。Leto 保留，Hermes 是独立服务，不迁移现有调用方。

开发源在 142 `/home/machine/projects/chaos`；生产 Docker 在 72。
用户已确认持久化使用 72 `/home/machine/data_volume/hermes`，无需在 35 安装共享盘。
用户当前 Windows 源码安装入口为 `AppData/Local/hermes/bin/hermes.cmd`，源码仍在
`C:/Users/gaoc3/projects/hermes-agent`，shim 使用其管理的 Python 工具运行。
本次生产源码固定 `cf4f3a7396814ffcaef69d9af09f7cfdade3ddbe`，不自动升级。
模型固定 `nvidia/nemotron-3.5-super-vl:free`，首先只配置一个 OpenRouter key。

## 分阶段交付与验收

1. 审计：读取用户 POC、网页版讨论、142源码、生产产业池、现有 MinIO 和 cronjob；记录选择理由。
2. 研究标准：独立 P0 审计规范、P1 产业、P2 细分环节、P3 公司、P4 市场，以及统一输出 Schema。
3. 运行：独立 Docker Hermes，单持久队列，严格顺序，有限重试，原始输入/结果/失败证据留存。
4. 首期：通过现有 cronjob 手动触发真实5份报告，检查真实工具、时间、证据、计算与归档。
5. 阅读：Cthulhu 按周分期，分类阅读机会、入场条件、指标、情景、反证和数据质量。
6. 周期化：首期完成后启用每周一北京时间08:00；验收幂等、任务回调和已有任务状态未变。

每个阶段必须依据实际状态验收。结构合法不等于事实经过独立核验；HTTP200不等于来源支持数字。

## 首期选择

生产地址：`http://192.168.31.72:8083/workbench/opportunity-discovery/industry-pool`。
页面是人工维护的研究分类树，并无股票排行，不能说从页面筛出了低估股票。
分类源码：`industry-scan-taxonomy.ts`；现场访问与哈希保存在 prompt selection snapshot。

| 顺序 | 主题 | 分类路径/依赖 | 目的 |
|---|---|---|---|
| 1 | A股市场机会与风险 | 市场环境 | 流动性、广度、估值、系统冲击及对两产业的影响 |
| 2 | 生猪养殖 | 农业与食品→畜禽养殖→生猪产业链→生猪养殖 | 延续用户POC，检验产能去化到现金流的链条 |
| 3 | 牧原股份002714.SZ | 必须引用当期生猪报告 | 公司兑现、估值预期差及入场观察 |
| 4 | 铜产业链 | 周期与价格→有色与贵金属→工业金属→铜 | 检验矿山/冶炼利润分配与需求、库存验证 |
| 5 | 紫金矿业601899.SH | 必须引用当期铜报告 | 权益产量、多金属业务、资本开支与入场观察 |

市场报告为软依赖：失败时不阻断产业，必须标注环境上下文缺失。
产业报告为公司硬依赖：未通过结构验证时公司跳过，避免把失败输出当事实。
后续扩展候选为存储和PCB，但必须细分产品/环节，首期不扩大覆盖。

## MinIO 与历史

复用下载研报的 `chaos-dev` / `chaos-prod` bucket。

```text
agent_research/
  prompt/v1/
    p0/standard.json
    p1/industry/{hog,copper}.json
    p2/subindustry/{hog-breeding,copper-mining}.json
    p3/company/{muyuan,zijin}.json
    p4/market/a-share.json
    schema/report.schema.json
    selection/industry-pool-snapshot.json
    manifest.json
  research_report/2026-W43/
    manifest.json
    runs/<run_id>.json
    <market|industry|company>/<topic_id>/<run_id>/
      report.json
      ledger.json
      calculations.json
      judgments.json
      attempts/<n>/{prompt,execution,validation,raw_report,failure}.json
```

`manifest.json` 最后上传。每次运行冻结所有输入、Schema及哈希；重新运行新建run_id，历史不覆盖。
观察期为最近完整 ISO 周（周一至周日），Asia/Shanghai；数据已知截止为实际运行时刻。
观察周之后披露的数据必须标为期后更新。月/季指标保持真实所属日期，不制造周度变化。

## 服务与契约

新应用 `app/projects/hermes_research`；外部研究核心为原版 Hermes CLI。
CLI使用query-file，实际联网和计算后写独立workspace的report.json，外层读取/验证/归档。
SQLite是任务状态账本，放72本地盘；MinIO为历史报告与证据。启动文件锁限制单worker。
中断恢复、已完成项复用、失败重试、回调outbox与依赖失败均有行为测试。

只读API：

- GET `/api/v1/research/periods`
- GET `/api/v1/research/periods/{period}`
- GET `/api/v1/research/reports/{run_id}/{topic_id}`

内部写入：POST `/internal/api/v1/research/runs`，需要独立Bearer token。
前端同源 `/hermes-api/` 仅代理GET，不提供写token或OpenRouter key。

## 研究输出与校验

中文研究对象置于机器元数据 envelope 的 `report` 字段。
包含总体判断、机会评估、入场观察、指标、六项条件、原始台账、计算、三情景、待验证、质量审计、来源。
六项条件分别保留触发标准、当前证据、反证和理由；只用满足/部分满足/未满足/数据不足。
服务端复算汇总，部分满足不计入完全满足。
日期、来源引用、有限数值、受支持算术运算、JSON Schema与重复键均程序校验。
源链接检查仅证明可达性，保留数字独立核验未完成的限制。
无效文件保留为失败证据，不被阅读接口发布为成功报告。

## 调度

任务名 `hermes_weekly_cycle_research`，初始注册为 DISABLED，首期验收后 ENABLED。
Cron `0 0 8 * * 1`，时区 Asia/Shanghai；ASYNC回调超时514800秒（小于6天），最大并发1，重叠SKIP。
执行市场→生猪→牧原→铜→紫金，优先完成一个行业到公司的完整案例，再展开第二个。
正常重复同一期与同一计划返回已有run，不重做。
强制重跑必须说明reason，保留旧报告。
现有cronjob支持绝对target_path，第一版复用已有`artemis` HTTP transport直达
`http://hermes:8090/internal/api/v1/research/runs`，不经过Artemis业务API，不改其采集配置。
内部token由生产私密config写入调度header，禁止纳入Git与前端资源。
ASYNC仅progress/final回调；LONGRUN才使用heartbeat契约。

现场读取OpenRouter key元数据确认当前账号免费模型每日50请求，按UTC日计数。
不为赶在一天内完成而降低研究深度，不自动切换模型。
配额不足时持久化waiting_quota及resume_after，在下一UTC日恢复并优先续同Hermes会话。
分钟级限流有限退避，日配额等待不耗普通失败重试次数；页面显示等待及北京时间恢复时间。
额度读数来自只读GET `/api/v1/key`，并非本系统任意估算。
规则出处：https://openrouter.ai/docs/api_reference/limits 。

## 部署与恢复

正式部署目录 `/home/machine/docker_deploy/hermes`，入口 `dockers-compose.yml`。
生产数据 `/home/machine/data_volume/hermes/{home,research,state}`，配置与env权限0600。
非root容器、无Docker socket；加入cronjob网络，仅主机loopback8090用于运维检查。
nginx加入hermes网络并增加只读代理，frontend用隔离HEAD+本任务文件构建，不能带上142其他未提交工作。
发布前备份nginx配置、活动frontend路径与文件哈希；验证后才启用新任务。
恢复时先禁用本次任务，保留MinIO历史与data_volume，恢复nginx/frontend；只停止新Hermes服务。
各服务原有镜像/容器、任务定义和状态在验收中比对，Leto保留。

## 运行证据

部署测试、真实模型返回、MinIO逐对象哈希、首期run及调度回调，统一写在
`logs/hermes-release-20261027/` 的私密运维文件及最终验收文档中。
该目录不能纳入Git。不得把测试fixture或用户本地POC冒充生产首期结果。


## 2026-10-28 范围与阅读迭代

- 新提示版本 `agent_research/prompt/v1.1/` 已在 dev/prod 各保存11个JSON，逐对象读回SHA256。原v1保留，历史run仍使用自己的冻结输入。生产manifest配置指向v1.1。
- 大盘专项P4改为A股整体机会、流动性、广度、估值与系统性传导，不围绕首期两产业展开；只有有证据影响主要指数/市场整体的板块、权重股事件才作必要例证。行业/公司深入研究由独立报告承担。
- P0补充吨/万吨、股本金额/股数/面值、A/H估值口径和正文倍数与计算表一致性；公司层四类底不强套市场报告。提示约束不等于事实已完成独立审计。
- 只读接口新增 GET `/api/v1/research/reports/{run_id}/{topic_id}/prompt`。返回归档原始query、分层document、query原字节SHA、分层文件canonical-json SHA，以及冻结prompt/schema整体SHA。来源是报告artifacts.prompt，不读取当前模板冒充历史输入。未成功报告返回404，分层哈希不一致返回409。
- Cthulhu左侧“报告 / 原始Prompt”切换，同一目录按周期折叠；收起只显示周期。展开包含分类与报告，不再重复单独的“本期研究”卡。页面靠左铺开，长query/JSON默认折叠，保留可读、原始JSON和下载。

独立内容审计发现，结构/计算表合法不能发现正文单位换算、覆盖倍数及核验范围的全部错误。修订使用新的run，不覆盖原始研究：原稿/原生session/审计请求及SHA/源run快照均留存。大盘、生猪复用原已归档对象，牧原、铜、紫金从各自原session按顺序定点修订。不能把修订准备或新run结构通过当作内容验收。
