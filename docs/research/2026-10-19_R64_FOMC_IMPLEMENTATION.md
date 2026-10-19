# FOMC 官方数值事实接入与验证

本轮按“先做可量化部分”的范围，将已完成三年交叉核验的官方政策决定接入现有宏观页。CPI、就业、美债、Brent、DXY继续独立展示；未加入公司评分或主观新闻分类。

## 产品行为

- 新增政策利率区间卡片：下限、上限、加息／降息／维持、正式宣布的调整幅度（bp）、正式公布时间；来源链接和说明放在底部折叠区域。
- 采集美联储官方RSS，选择最新正式FOMC声明，再读取声明本身。会议纪要不作为新决定。每分钟采集一次，复用45秒缓存与既有失败退避。两次HTTP取数不代表发布后必能在一分钟内获得数据，实际到达时间另存。
- 上下限一次提交；只有完整匹配的区间才生成一条事实提醒。新决定和数值修订分别保留；重复读取、并发、服务重启不重复提醒。维持不变也是一次新的正式决定。
- 超过24小时的历史声明补入页面而不广播；当前接入的9月声明属于历史补录。提醒使用中性事实等级，不自动解释成利空或预测下跌。
- 新客户端独立订阅`policy_events=true`；老标签页继续读取原有提醒类型。

## 存储与约束

复用`ods.macro_risk_release`保存`FED_POLICY_TARGET_LOWER/UPPER`，单位percent，来源`federalreserve`（注册ID22）。`raw_payload.source_row`保留两个边界、正式调整bp、方向、声明链接与发布时间；HTTP原始响应哈希与解码文本哈希分别保留。

`scheduled_at`与`source_actual_updated_at`为声明正式发布时间，`first_seen_at`为本次采集完成时间，`received_at`为SQL接收时间。不给历史采集补造事前可见性。无预期共识与参考月份；前区间由实际区间减正式宣布调整推导，原始证据明确标记其推导口径。

复用`dwd.us_risk_event_notice`保存`POLICY_RELEASE/POLICY_UPDATE`，资产FOMC，指标`FED_POLICY_TARGET_RANGE`，每条证据含两个发布观察ID。语义指纹覆盖整个区间，使只修订下限时上限观察也对应同一版本；HTTP页面无关变化不制造修订。

迁移`0027_fed_policy_facts.sql`仅增加来源与既有表约束，不新建业务表。通过迁移账本与校验和管理重复部署。部署顺序为PhoenixA兼容存储与读取→Aegis→Artemis采集→前端；一旦写入新事实，回滚保留能读取新来源的后端版本。

## 已完成验证（部署前）

- 官方来源实际采集成功；运行时解析器与保存的25份官方声明逐份一致。
- Artemis相关采集测试141项、Aegis全量295项、Go全量包检查通过。
- 隔离Unix socket PostgreSQL14运行完整迁移、SQL约束、真实Go HTTP服务、Artemis sink和真实Aegis路由；官方实际数据10项链路检查全部通过。重复提交0新增，历史回看不提前看到本次入库，历史声明不广播，原CPI、就业和行情事实保留。数据库已停止。
- 合成生命周期明确单独验证：加息、降息、维持；并发四消费者；重启；部分区间；下限修订与恢复；历史补录。合成时间不作为真实市场接收时间。
- 干净前端源码与隔离Chromium完成35项组件/API回归。部署脚本66项通过。

证据位于142工作区`logs/macro-r64-policy-fixture.json`、`logs/macro-r64-private-pg/results.json`、`logs/macro-r64-private-pg/policy_runtime_verification.json`、`logs/macro-r64-ui-tests/results.json`与本轮各测试日志。该文档记录实现及部署前验证；生产上线另以发布验收记录为准。

版本：PhoenixA1.53.0、Artemis0.70.0、Aegis0.14.0、前端0.51.0。更快Brent、持续更新的收益率/DXY以及30年盘中来源仍是独立未完成项，FOMC接入不代表这些来源时效已解决。

## 后续发布验收

本轮已完成142和生产验收；修订计数修复后Aegis为296项，部署工具补齐元数据检查后为67项。当前上线版本与证据见[FOMC发布验收](2026-10-19_R64_FOMC_RELEASE.md)。
