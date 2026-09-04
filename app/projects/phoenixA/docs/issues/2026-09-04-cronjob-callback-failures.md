# Cronjob 市场数据任务回调失败与财务报表慢写复盘

- 日期：2026-09-04
- 涉及服务：Cronjob、Artemis、PhoenixA、AmazingData/TGW、PostgreSQL
- Artemis 修复版本：v0.58.1
- PhoenixA 修复版本：v1.47.1
- 状态：已部署并通过生产 canary

## 1. 背景

2026-09-01 至 2026-09-02，生产 Cronjob 中持续出现 `CALLBACK_FAILED`。最初现象集中在 Artemis 的 AmazingData 下载任务，既有供应商查询阶段的“查询失败”，也有下载已经完成后、写入 PhoenixA 时的超时。

需要特别澄清：这些记录并不是 Cronjob 回调 HTTP 请求本身无法送达。Cronjob 收到的回调请求是 HTTP 200；`CALLBACK_FAILED` 表示下游 Artemis 最终回调报告任务失败。定位时必须继续查看 Artemis 的失败阶段与子任务日志，不能只依据 Cronjob 状态名判断网络回调故障。

本次审计到 10 条失败记录，共四种任务：

| 任务 | Run ID | Cronjob 最终错误摘要 |
| --- | --- | --- |
| 配股 | 909 | 第一个子任务调用 AmazingData 返回“查询失败” |
| 利润表 | 910、941、942、943 | 第一个子任务超时 |
| 申万行业权重 | 913、934、966 | PhoenixA sink 失败或子任务超时 |
| 资产负债表 | 940、944 | 第一个子任务调用 AmazingData 返回“查询失败” |

## 2. 排查过程

### 2.1 核对 Cronjob 失败全集

通过生产 Cronjob 的 `/api/v1/runs/active` 接口，以 `CALLBACK_FAILED` 和 2026-09-01 为起点读取完整窗口，确认失败不是大量互不相关的问题，而是上述四类任务重复发生。

### 2.2 对比用户最小测试与 Artemis 调用方式

用户提供的 `app/projects/artemis/tests/tmp.py` 直接以单只 `000001.SZ` 调用 AmazingData，可以完成下载。对比 Artemis 日志后发现：

- 失败的资产负债表和配股子任务一次向 SDK 传入 100 只证券；
- 生产进程内以单只证券执行资产负债表 canary 时，下载阶段在约 2.6 秒内完成并生成 196 行；
- 单只配股 canary 在约 1.3 秒内完整成功；
- 因此这两个接口的问题是供应商端点对大批量请求不稳定，不是等待 180 秒或 10 分钟就必然能够解决的慢查询。

结论是按端点配置请求粒度，而不是在代码里写死统一限制：资产负债表和配股每个子任务 1 只证券，已经验证能接受 100 只的其他财务接口仍保留 100 只。

### 2.3 区分下载超时与 PhoenixA 写入超时

Run 943 的日志证明利润表第一批 100 只证券已经下载成功：

- AmazingData 下载约 18 秒；
- 后处理得到 76,233 行；
- 失败发生在 `upsert_financial_statements`，当时 Artemis 内部 HTTP 客户端默认超时仅 5 秒。

Run 966 的申万行业权重也已经下载并后处理成功，但一次向 PhoenixA 发送约 31 万行，随后在 sink 阶段超时。该任务同时需要过滤 PhoenixA 注册表中不存在的退市证券，避免任意一条无效证券使整批写入返回 400。

### 2.4 首次部署后的资产负债表异常

Artemis v0.58.1 首次部署后，四项小范围 canary 中配股、利润表、申万行业权重通过，资产负债表出现新错误：

```text
Server disconnected without sending a response.
```

同一请求在 Artemis 与 PhoenixA 中使用 trace ID `6b688621d546a623775b3ae770eaf65f` 关联后，得到以下时间线：

1. AmazingData 单只查询成功；
2. Artemis 后处理得到 196 行资产负债表；
3. PhoenixA PostgreSQL `INSERT ... ON CONFLICT DO UPDATE` 耗时 `10.392987s`；
4. PhoenixA access log 记录 HTTP 200，总耗时 `10.963454s`；
5. PhoenixA 生产 `http_server.write_timeout` 当时只有 `10s`；
6. 数据库事务实际已经提交，但服务端写响应的连接超过 10 秒期限，Artemis 因没有收到响应而把任务判为失败。

这解释了“PhoenixA 日志显示 200、数据库也有数据，但 Artemis 仍报告断连”的表面矛盾。

### 2.5 数据库慢写核心：为什么 196 行需要十秒

对生产 PostgreSQL 做只读审计，结果如下：

| 指标 | 值 |
| --- | ---: |
| `ods.financial_statement` 估算存活行 | 2,358,444 |
| 死元组 | 597 |
| 表大小 | 3,290,382,336 bytes |
| 索引大小 | 1,932,394,496 bytes |
| 该证券 196 行 `data_json` 总大小 | 293,382 bytes |
| 单行 `data_json` 平均/最大大小 | 1,497 / 1,766 bytes |
| 用户触发器 | 0 |

表上除主键、冲突唯一索引和多个查询索引外，还有：

```sql
CREATE INDEX idx_fs_data_gin
ON ods.financial_statement USING gin (data_json jsonb_path_ops);
```

真正的问题不是“196”这个行数，而是原实现对已存在且内容完全相同的历史数据仍执行无条件更新：

```sql
ON CONFLICT (...) DO UPDATE SET
    security_name = EXCLUDED.security_name,
    ann_date = EXCLUDED.ann_date,
    actual_ann_date = EXCLUDED.actual_ann_date,
    comp_type_code = EXCLUDED.comp_type_code,
    data_json = EXCLUDED.data_json,
    updated_at = EXCLUDED.updated_at
```

这会产生新的 heap tuple，并重复维护大表上的 JSONB GIN 索引。GORM 还因为 `data_json` 有数据库默认值而生成 `RETURNING id, data_json`，把刚写入的宽 JSON 再从 PostgreSQL传回 Go。该 canary 的 196 行此前已经写入，理论上是一次无变化的幂等重跑，却仍承担完整的物理重写成本。

死元组数量很低、表上没有用户触发器，因此本次没有证据支持“触发器异常”或“严重未清理膨胀”是主要原因。生产未安装 `pg_stat_statements`，所以本次无法取得长期语句平均值；结论来自请求级 trace、GORM 慢 SQL 和数据库对象统计的交叉验证。

这条慢写的完整技术因果链是：

```text
196 行相同历史数据再次输入
  -> 唯一键全部冲突
  -> 旧 SQL 对相同内容仍执行 196 次 UPDATE
  -> 生成 heap 新版本、维护 B-tree/JSONB GIN 索引并写 WAL
  -> RETURNING id,data_json 把宽 JSON 再传回并解码
  -> PostgreSQL SQL 10.392987s
  -> PhoenixA 请求 10.963454s，超过 write_timeout=10s
  -> 数据库事务已提交，但响应连接被服务端截止
  -> Artemis 收到断连并向 Cronjob 回调业务失败
```

因此，核心性能问题不是 PostgreSQL “连 196 行都写不动”，而是旧 upsert 把一次本应
几乎无写放大的幂等重跑，变成了对大表和宽 JSONB 索引的完整物理更新。10 秒 HTTP
超时只把这个数据库问题转化成了上游可见故障。

### 2.6 数据库慢查询/慢写是怎样排查出来的（重点）

下面是本次采用、以后也应复用的排查顺序。顺序很重要：先确认慢在哪一层，再进入
PostgreSQL；否则很容易把供应商下载慢、HTTP 响应超时和数据库执行慢混为一谈。

#### 第一步：用同一个 trace 切开四层耗时

1. 在 Cronjob run 中取得 run ID、trace ID、状态、开始/结束时间和最终错误。
2. 在 Artemis 结构化日志中找到 `phase=execute/post_process/sink` 的 `duration_ms`。
3. 用同一 trace 在 PhoenixA access log 中取得 HTTP 状态和总耗时。
4. 在 PhoenixA GORM slow SQL 日志中取得 SQL 耗时、影响行数和实际生成的 SQL。

本次同一请求的证据是：下载和后处理已成功，GORM SQL 为 `10.392987s`，PhoenixA
HTTP 总耗时为 `10.963454s`。SQL 占请求总时间约 95%，所以瓶颈在数据库写入路径，
不是 Artemis 到 PhoenixA 的局域网传输。PhoenixA 有 HTTP 200 且数据库有记录，说明
事务已提交；Artemis 的断连则由 10 秒服务端 write timeout 解释。

#### 第二步：在慢请求执行期间抓活动会话、等待和锁

以下查询只读，应该在复现请求尚未结束时执行：

```sql
SELECT pid, state, wait_event_type, wait_event,
       clock_timestamp() - query_start AS elapsed,
       pg_blocking_pids(pid) AS blocking_pids,
       left(query, 300) AS query_sample
FROM pg_stat_activity
WHERE datname = current_database() AND state <> 'idle'
ORDER BY query_start;

SELECT blocked.pid AS blocked_pid,
       blocker.pid AS blocker_pid,
       clock_timestamp() - blocked.query_start AS blocked_for,
       blocked.wait_event_type, blocked.wait_event,
       left(blocked.query, 200) AS blocked_query,
       left(blocker.query, 200) AS blocker_query
FROM pg_stat_activity AS blocked
CROSS JOIN LATERAL unnest(pg_blocking_pids(blocked.pid)) AS b(pid)
JOIN pg_stat_activity AS blocker ON blocker.pid = b.pid;
```

判读方法：

- `wait_event_type=Lock` 且 `blocking_pids` 非空：先找长事务和阻塞者；
- IO 类等待：继续检查表/索引规模、缓存命中和存储压力；
- 长时间 `active` 且无等待：重点看 CPU、表达式计算、JSONB 比较和索引维护；
- PhoenixA 没有对应会话：瓶颈还没进入 PostgreSQL，应回到 handler/网络层。

本次没有发现触发器或严重死元组膨胀证据。慢请求发生时没有同步保存
`pg_stat_activity` 快照，因此不能绝对排除当时存在瞬时锁等待；文档不把“没有快照”
写成“已经排除锁”，最终判断依赖 SQL 耗时、对象统计和相同输入 A/B 结果的组合证据。

#### 第三步：审计表、索引、死元组、触发器和行宽

```sql
SELECT n_live_tup, n_dead_tup, last_vacuum, last_autovacuum,
       last_analyze, last_autoanalyze
FROM pg_stat_user_tables
WHERE schemaname = 'ods' AND relname = 'financial_statement';

SELECT pg_size_pretty(pg_relation_size('ods.financial_statement')) AS heap,
       pg_size_pretty(pg_indexes_size('ods.financial_statement')) AS indexes,
       pg_size_pretty(pg_total_relation_size('ods.financial_statement')) AS total;

SELECT indexrelname, idx_scan,
       pg_size_pretty(pg_relation_size(indexrelid)) AS index_size
FROM pg_stat_user_indexes
WHERE schemaname = 'ods' AND relname = 'financial_statement'
ORDER BY pg_relation_size(indexrelid) DESC;

SELECT indexname, indexdef
FROM pg_indexes
WHERE schemaname = 'ods' AND tablename = 'financial_statement';

SELECT tgname, pg_get_triggerdef(oid)
FROM pg_trigger
WHERE tgrelid = 'ods.financial_statement'::regclass AND NOT tgisinternal;

SELECT count(*) AS rows,
       round(avg(pg_column_size(data_json))) AS avg_json_bytes,
       max(pg_column_size(data_json)) AS max_json_bytes
FROM ods.financial_statement
WHERE security_id = <本次证券 ID>;
```

这些查询回答的是“每次冲突更新到底需要维护什么”：本次表约 235 万行，表加索引约
5.22 GB；196 行 JSONB 合计约 293 KB，且存在 `jsonb_path_ops` GIN 索引。即使输入
只有 196 行，无条件 UPDATE 仍要创建新行版本、维护多个索引和 WAL。`n_dead_tup=597`
且无用户触发器，排除了“触发器风暴”和“严重 autovacuum 落后”两个常见猜测。

#### 第四步：展开 ORM 实际 SQL，核对冲突更新与返回字段

不能只看到代码里调用 `CreateInBatches` 就停止。应从 GORM 日志确认：

- `ON CONFLICT` 六列是否与唯一索引一致；
- 已存在且内容相同的行是否仍无条件进入 `DO UPDATE`；
- `updated_at` 是否令每次重跑都成为真实变更；
- `RETURNING` 是否包含调用者不用的宽 `data_json`；
- 一个 batch 内是否有重复冲突键而触发 SQLSTATE 21000。

本次正是在实际 SQL 中确认了“无条件更新 + `RETURNING id,data_json`”。这两个细节
分别造成写放大和返回放大；它们比单纯把 batch 从 200 改成更小更接近根因。

#### 第五步：使用长期统计和执行计划，但控制生产风险

```sql
SELECT extname FROM pg_extension WHERE extname = 'pg_stat_statements';

SELECT calls, rows, total_exec_time, mean_exec_time,
       left(query, 300) AS query_sample
FROM pg_stat_statements
WHERE query ILIKE '%financial_statement%'
ORDER BY total_exec_time DESC LIMIT 20;
```

生产当时没有安装 `pg_stat_statements`，所以文档明确保留这个证据缺口，没有用一次
请求推断长期平均值。后续启用后，应同时看 calls、总耗时、均值、行数和高分位监控。

普通 `EXPLAIN` 不执行写入，但只提供估算。`EXPLAIN (ANALYZE, BUFFERS, WAL)` 对
`INSERT/UPDATE` 会真实执行，不能在生产高峰直接运行；优先在测试库/副本用脱敏同规模
数据复现。如确需在生产低峰验证，应先评估并设置 `lock_timeout`、`statement_timeout`，
放在 `BEGIN ... ROLLBACK` 中。必须注意：回滚仍会获取锁、做 IO 并产生 WAL，不是
“零影响只读”。

#### 第六步：保持输入不变做 A/B 验证

修复前后必须使用同一证券、同一日期范围和完整 196 行。只缩小日期、删除 JSON 字段或
跳过 sink 虽然会变快，却改变了最终结果，不能证明数据库问题已解决。本次修复后相同
输入的 PhoenixA HTTP 耗时从 `10.963s` 降到 `0.622s`，且 196 行仍完整处理；这才证明
优化来自跳过相同冲突更新和消除宽字段回传。

## 3. 根因

本次失败不是单一超时值造成，而是四个问题叠加：

1. 资产负债表和配股端点使用了过大的 AmazingData 查询批量；供应商重试后仍直接返回“查询失败”。
2. Artemis 内部 HTTP 客户端的 5 秒默认超时不足以覆盖合法的 PhoenixA 批量写入。
3. PhoenixA 生产 HTTP 服务端的 10 秒写超时短于实际数据库事务，导致“数据库成功、响应断连、上游判失败”。
4. 财务报表历史重跑虽然在业务语义上是幂等的，但物理实现无条件重写相同行和 GIN 索引，放大了延迟与 WAL/IO 成本。

申万行业权重另有一个载荷粒度问题：后处理后的约 31 万行曾作为单个 HTTP 请求写入，失败影响整个子任务。

## 4. 解决方案

### 4.1 Artemis v0.58.1

- `task-prod.yaml` 中资产负债表和配股设置 `codes_per_child: 1`；其他已验证的财务/公司行为端点保留原批量。
- 财务报表、公司行为和申万任务传给 AmazingData 的缓存路径统一补齐末尾目录分隔符，符合供应商 SDK 以字符串拼接 `local_path` 的行为。
- Artemis 内部 HTTP 客户端超时从 5 秒提高到 120 秒。
- 申万行业权重和行业日行情使用配置项 `sink_batch_size` 分批写入，生产为每批 5,000 行；父任务向子任务传播该参数和 900 秒子任务超时。
- 申万行业权重保留 `current_only: true`，写入前过滤 PhoenixA 当前注册表中不存在的证券。
- 所有请求粒度、sink 粒度和子任务超时都由配置控制，没有在任务实现中加入生产证券白名单或数据裁剪。

相关实现：

- `app/projects/artemis/artemis/engines/task_engine/download/zh/base_financial_statement.py`
- `app/projects/artemis/artemis/engines/task_engine/download/zh/base_corporate_action.py`
- `app/projects/artemis/artemis/engines/task_engine/download/zh/stock_zh_a_industry_weight_swhy_child.py`
- `app/projects/artemis/artemis/engines/task_engine/download/zh/stock_zh_a_industry_daily_swhy_child.py`
- `app/projects/artemis/config/task-prod.yaml`
- `app/projects/artemis/config/config-production.yaml`

### 4.2 PhoenixA v1.47.1

- 生产 `http_server.read_timeout` 和 `write_timeout` 从 10 秒提高到 120 秒，作为新数据或真实变更写入的响应时间边界。
- 财务报表 `ON CONFLICT DO UPDATE` 增加 `IS DISTINCT FROM` 条件；仅当 `security_name`、公告日期、公司类型或 `data_json` 确实变化时更新。
- `updated_at` 不参与变化判断；无变化的重复输入不再人为刷新更新时间，真实内容变化仍同步更新它。
- GORM 的 `RETURNING` 限定为 `id`，不再把宽 `data_json` 回传给 DAO。
- 保留 `idx_fs_data_gin`，没有用牺牲 JSONB 查询性能的方式换取写入速度。

相关实现：

- `app/projects/phoenixA/internal/dao/financial_statement_dao.go`
- `app/projects/phoenixA/internal/dao/financial_statement_dao_test.go`
- `app/projects/phoenixA/config/config-production.yaml`

## 5. 验证结果

### 5.1 自动测试

- Artemis 完整测试：`497 passed`。
- Artemis 五份开发/生产 YAML 均成功解析。
- PhoenixA 完整 Go 测试：`go test ./...` 通过。
- 仓库 `git diff --check` 通过。

### 5.2 生产 canary

PhoenixA v1.47.1 部署后，对相同的已存在数据再次运行：

| Canary | 实际处理量 | 修复后结果 | 端到端耗时 |
| --- | ---: | --- | ---: |
| 资产负债表 `000001.SZ` | 196 行 | SUCCESS | 1.340s |
| 配股 `000001.SZ` | 单证券 | SUCCESS | 0.153s |
| 利润表 `000001.SZ` | 589 行 | SUCCESS | 0.669s |
| 申万行业权重 `801010.SI`，两日窗口 | 208 行 | SUCCESS | 0.864s |

资产负债表 PhoenixA HTTP 写入由修复前 `10.963s` 降到 `0.622s`。196 行仍完整进入 sink；性能改善来自跳过内容相同的冲突更新，不是减少行、字段或日期范围。

数据库排查排除了用户触发器和严重死元组膨胀；因慢请求现场没有留存活动会话快照，
瞬时锁等待只能标记为未证实，而不能声称已彻底排除。生产缺少长期 SQL 统计的证据边界
也已明确记录，后续由 `pg_stat_statements` 补足。

申万 canary 特意使用 `sink_batch_size: 2` 验证多批调用与行顺序保持；生产配置仍为 5,000。

## 6. 数据语义与恢复行为

- 公共 TaskCode、请求日期边界、证券范围、PhoenixA 冲突键和最终业务字段均未改变。
- 查询与写入拆分只改变执行粒度，不增删最终结果。
- 已经提交但因响应断连被 Cronjob 记录为失败的批次，可以安全重跑；条件 upsert 会快速跳过相同数据。
- 对确有变化的财务报表，仍执行原有字段覆盖并更新 `updated_at`。
- 任一分批写入失败时，任务继续失败并留下明确批次编号；已经成功的批次可由下一次幂等重跑补齐，不会通过吞掉错误伪装成功。

## 7. 后续观察项

- 观察下一轮全量资产负债表、利润表、配股和申万行业权重 Cronjob 的最终状态与每子任务耗时。
- 建议生产 PostgreSQL 启用并纳入治理的 `pg_stat_statements`，持续监控财务表 upsert 的调用次数、均值和高分位延迟。
- 为 PhoenixA bulk upsert 增加输入行数、实际插入/更新/跳过行数和数据库耗时指标，以便区分“上游下载慢”和“sink 慢”。
- 如真实新增/变化的 200 行批次仍经常接近 120 秒，再基于指标调整 Artemis 的配置化 `sink_batch_size`；不要直接删除 GIN 索引或改变数据范围。
