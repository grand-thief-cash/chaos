# Hermes Prompt 复核与周期阅读迭代

记录时间：2026-10-28T21:46:34+08:00。
本文件记录已发布的界面与修订机制，**首期内容总验收仍未通过，周任务尚未启用**。

## 用户反馈的实际交付

生产入口：http://192.168.31.72:8083/agent-research/weekly?period=2026-W43

1. 取消研究页最大宽度居中限制，靠左使用可用宽度并缩小留白。
2. 每个自然周独立折叠；收起仅显示周期，展开包含分类与报告，不再重复单独“本期研究”卡。轮询不会重开已收起的周期或替换当前阅读选择。
3. 左栏增加报告/原始Prompt选项卡，读取报告实际执行时冻结的query和分层JSON，展示原对象与SHA，可读/原始JSON切换、复制与下载。长query及各层文件默认折叠。当前模板不替代历史Prompt。
4. 新Prompt版本v1.1的市场P4聚焦A股整体机会、流动性、估值、广度和系统性传导；只在有影响指数或市场整体的证据时引用板块/权重股，不展开独立个股研究。原v1保持可追溯。

## 已验证的发布

- Backend0.1.2：`hermes-research:v0.1.2-54dc8ba25041`，只读冻结Prompt接口已上线；41项应用测试通过。
- Cthulhu0.56.2：115项测试和生产构建通过，封存archive SHA256 `babbba433ea34fa1f34d3b4bc4826958d0d5330726d649fec037ed72df6438dd`；80个发布文件经HTTP逐个核对。
- CUA实际浏览器验收：桌面靠左、周期收起只显示周期、真实冻结Prompt及可解析原始JSON；390px窄屏没有文档横向溢出，全局菜单可收起。生产页面无console/page错误。
- 多周目录与轮询保留状态采用组件测试；生产目前只有一个ISO周，不能把多周fixture当作生产历史。
- dev/prod各11份v1.1 JSON已seed并读回SHA，原v1不覆盖。生产manifest指向v1.1，历史修订继续使用其原冻结v1输入。
- Leto及原53个任务完整定义与启停状态保持不变；task68仍DISABLED。

## 首期内容修订的真实边界

原研究run `4fde85a5acc14084a14b11e0d06a95d3` 五份完成，scheduler run41973成功回调。真实额度恢复后Mu、Cu分别原session续跑，且严格顺序；不是仅检查点保留。

独立审计发现单位、覆盖倍数、来源范围、股本口径和文字断言问题。原会话修订run `d6710ee1bc19409f80b53acc742bea52` 五份完成；紫金核心数值与16项算术已修正，但仍有部分旧断言/时间元数据残留。JSON合法或工具调用成功不能替代内容验收。

新的精确CAS run `dfb6d3039d2148a6a5d3a7894022b3d9` 已受锁准备并由原worker接续，复用大盘/生猪，按原session依次执行牧原40、铜19、紫金22条经独立审计的字段补丁。它们保留金融台账值、计算输入结果、来源URL与观察周。工具做全量expected前值核对，全部通过才生成新的文件，保留独立审计身份、原生成时间及逐字段差异；不把复核冒称新抓取原文。冻结Schema仍由外层研究服务验证。

两代原run、原report/raw及其哈希全部保留。相同审计请求幂等复用同一修订run；父快照、来源对象与原生session必须逐层匹配。修订/补丁工具50项隔离测试和三套实际base/patch预检通过。

截至2026-10-28 21:12，北京时间，实际免费额度49/50，仅余1次。仍使用唯一指定模型nvidia/nemotron-3.5-super-vl:free，不做额外模型probe；不足时保留队列，下一恢复窗口为2026-10-29 08:05北京时间。

## 最终还需验收

- 三份精确CAS真实执行、实际输出/receipt与审计预期一致，且原始台账/计算/URL不变。
- 五份最终报告同时覆盖机会、入场验证、反证与明确的数据缺口；不把data_incomplete改成全面独立核验完成。
- 原scheduler成功回调、新版页面和MinIO档案均复核后，启用已有task68每周一08:00 Asia/Shanghai；再次核原53任务与Leto。
- 更新最终验收记录，再移除临时Codex接续安排。

持久证据在142 `logs/hermes-release-20261027/`，界面证据在 `logs/hermes-front-release-v0562-20261028-201712/cua-production-ui-acceptance.json`。这些目录含私密运维材料，不应整体加入Git。


## 每周表达式的生产预览

2026-10-28再次通过生产GET `/api/v1/tasks/cron-preview` 只读验证任务68表达式，实际返回下一两次为2026-11-02、2026-11-09北京时间08:00。任务仍DISABLED，未触发新研究。
当前cronjob引擎按服务器本地时区匹配，task.Timezone是元数据；本次生产预览确认为+08:00，不能仅靠配置字段认定调度时区已生效。后续迁移需以实际预览验证。
最终内容通过后使用现有任务的PATCH `/api/v1/tasks/68/enable` 启用并读取状态复核，无需重建任务或重写含私密header的完整定义。


## 真实额度暂停与最终只读验收

2026-10-28 21:48:57，本轮实际遇到每日免费额度429，外层已持久化waiting_quota；22:26只读provider metadata确认50/50。原Mu session已通过官方gateway控制确认already_idle，Cu/Zi尚未开始。Mu仅完成路径与SHA预检，尚无本轮report文件，不能称81条CAS已经执行。生产API显示2/5（两份复用）、恢复时间2026-10-29 08:05，北京时间。服务保持ready，53任务、旧run payload/来源对象SHA和所有容器身份未变。

新增纯只读工具 `deploy/scripts/verify_hermes_review_outputs.py`，SHA256 `f553a4042458c09a938eaab25aea04f00d6f659417fb120af7bbd0b70216eb2d`。23项隔离测试通过，包括未完成不误判、伪造receipt但正文未改、额外数字/URL改动、模型/session不符和三套真实审计kit。

最终比对包括：批准base/patch/script哈希及跨代快照、按实际修订时间在内存复算的完整预期报告、原raw与本地文件、服务端唯一允许的六项计数规范化、金融数值与计算输入结果不变、真实JSONL工具调用/回调及原session中的对应记录、当期上游实际输入。它不把本来未核验的财务输入认作全面独立核验。

当前在142通过既有只读SSH执行器运行（脚本通过stdin传入生产容器，无需发布文件或重启）：

```bash
cd /home/machine/projects/chaos
python3 /tmp/hermes_prod_audit.py \
  --run-id dfb6d3039d2148a6a5d3a7894022b3d9 \
  --script /home/machine/projects/chaos/deploy/scripts/verify_hermes_review_outputs.py
```

也可在生产容器用其Python从stdin运行同一已校验源码：`docker exec -i hermes /opt/research/.venv/bin/python - --run-id dfb6d3039d2148a6a5d3a7894022b3d9`，输入为142上该工具文件。

退出码0表示verified，2表示pending，3表示命令证据需人工复核，1表示拒绝。安全的额外程序校验命令如需复核，不应为迎合验证器而重新调用模型。实际只读运行已返回pending/read_only=true/model_calls=0，未写生产DB或MinIO；尚不能启用task68。
