# 宏观风险 V1 生产发布与验收

2026-10-17，北京时间。142 开发测试；72 应用；35 PostgreSQL / Redis。

入口：[宏观风险](http://192.168.31.72:8083/workbench/risk/macro)。

## 已发布服务

| 服务 | 版本 | 功能提交 |
| --- | --- | --- |
| PhoenixA | v1.50.0 | b4c820eb0a382008a366a7ad3f1e35b4f54874ec |
| Artemis | v0.66.0 | ba570bbcb7649db227c6f8bf3932139bbf34a1bc |
| Aegis | v0.10.0 | f4d71f63384ade0a2dd02e3e9408ef1779f28228 |
| Cthulhu | v0.47.0 | 4c8509a262fabb496361944ded496b584008eebf |

应用构建提交：`e0f90c7ab70b8ac2a30373389e25316c1cf88db5`。三个后端镜像 revision 标签均匹配该提交。发布工具修正提交为 `3e5ab23`，只修正生产挂载配置位置和保留原运行环境，不改变应用源码。

代码/changelog 均在142提交，未包含用户原有暂存的 Leto、AI review 等工作。没有推送远程仓库。

## 构建与数据验证

- 干净应用源码重新运行 Python 92 项测试，全数通过。
- PhoenixA 全量 Go 测试通过，静态二进制构建通过。
- Angular 开发与生产构建通过；生产初始包2.14MB，有既有预算和 dayjs CommonJS 警告，无编译错误。
- 既有 go.sum/vendor 未跟踪，发布工具固定其副本并保存 dependency-hashes.json；不混入其他未提交业务源码。
- 72上的实际 Aegis / Artemis 镜像分别完成无网络导入/config preflight；Aegis容器健康，/health 返回0.10.0和production。
- 生产首次采集及之后分钟任务成功；原40个启用下载任务在维护期间暂停新派发，未取消运行任务，切换后全部恢复。

35 `security_prod` 实际表计数：

| 表 | 行数 |
| --- | ---: |
| ods.macro_risk_observation | 226 |
| dwd.macro_risk_snapshot | 2 |
| dwd.macro_risk_alert | 2 |

观测包括 Brent 日值69、报价1，四类美国 CPI 各16，美债日值91、报价1。周末同一报价重复取得不生成重复记录。背景评估持续运行且 last_error=null，重复评估没有增加事件。

PhoenixA旧证券查询返回200，新宏观 overview 返回三类有效值；没有改动旧行情、财报、宏观事实表或旧下载游标。

## 调度与 Redis

| 任务 | 生产ID | 模式 | Asia/Shanghai cron |
| --- | ---: | --- | --- |
| macro_risk_quotes | 57 | ASYNC | `0 * * * * *` |
| macro_risk_full | 58 | ASYNC | `0 5 6,22 * * *` |

两者启用、max_concurrency=1、overlap=SKIP。异步回调先在142验证成功，再用于生产。开发39/40仅手动测试，仍保持DISABLED，避免持续下载。

Redis共同实例35:6379：PhoenixA dev/prod=0/1，Artemis=2/3。四库短TTL隔离探针通过；生产PhoenixA配置DB1，生产Artemis从其挂载配置/环境连接DB3并PING成功。其他现有Chaos服务未启用Redis，后续服务从4/5分配。未FLUSHDB、未删除或迁移旧key。

实际生产Artemis挂载文件为 `/home/machine/data_volume/artemis/config/config.yaml`，并非开发机的config-production.yaml。发布只改变redis.db与新增任务配置，保留原运行环境，并补齐所需的Redis凭据环境变量；秘密只在生产私有配置中，未写Git。

## 前端及备份

生产 Nginx 继续服务 `/usr/share/nginx/html/browser`，未重启共享Nginx。仅原子切换应用目录，旧散列JS保留给已打开标签页。

实际服务的index.html SHA256：`c517a04af69af7e5315dbdd0939626a01797ffb5edde7c46d4555c89e8b6ebf2`，与构建产物一致，nginx -t通过。

- 生产配置/compose基线：`/home/machine/docker_deploy/macro-risk-20261017-131218`（私有目录）。
- 原前端：`/home/machine/data_volume/nginx/html/browser.backup-macro-20261017-131218`。
- 142构建、依赖哈希和manifest：`logs/macro-release-e0f90c7ab70b-20261017-130652`。
- 142验收摘要：`logs/macro-production-acceptance-20261017.json`。
- 旧镜像phoenixa:v1.49.4、artemis:v0.65.0仍保留。

需要回退时先停57/58新任务和Aegis后台，再使用私有基线中的原compose/image恢复旧应用，并恢复browser备份目录。数据库新增三表和已采观测保留，不用删除数据回退代码。Redis隔离可独立保留，不必恢复混库。

## 尚未宣称完成的验证

1. 美债公网报价取到过真实值，但在142和72的重复请求仍会断连；日值回退已经验证。不能宣称公网盘中通路持续稳定或有实时SLA。Brent国际期货列表与CPI/FRED是本次正式选择。
2. 周末无法测出交易时段到达延迟。源时间完整保留，没有将抓取时刻冒充报价时刻。
3. 管理员浏览器策略拒绝142:4200及新浪页面，未绕过；视觉/浏览器交互验收未完成。构建、接口、数据库和定时任务验证不能替代这一项。
