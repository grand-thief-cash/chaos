# Skill: Cronjob 任务异常排查 (CRONJOB_ISSUES_DETECTION)

> 本 skill 指导如何排查 Chaos 平台定时任务（cronjob -> artemis -> phoenixa 链路）的生产异常。
> 触发场景：用户说 "XX 任务卡在待回调/一直 RUNNING/没有回调/超时/失败了，帮我排查"、
> "http://192.168.31.72:8083/cronjobs/tasks/{id} 页面任务异常" 等。
> **敏感信息（密码、密钥）一律不写入本文件**：SSH/数据库凭证存放在仓库
> `deploy/scripts/deploy_*.py` 中，排查时先读该脚本获取连接方式。

---

## 0. 平台拓扑与访问方式

```
192.168.31.72 (生产宿主机, nginx:8083)
├── nginx:8083        静态托管 cthulhu (Angular SPA) —— 前端页面入口
├── cronjob:8082      调度器 (Go)    —— /api/v1/runs /tasks 等
├── artemis:8084      执行器 (Python/FastAPI) —— 实际下载/计算任务
└── phoenixa:8085     数据中台 (Go)  —— registry / watermark / upsert
PostgreSQL: 192.168.31.35 (DB: cronjob_prod / phoenixa_prod)
```

- SSH 到 72 宿主机与 35 数据库机的凭证：读 `deploy/scripts/deploy_*.py`（paramiko 连接信息）。
- 数据库连接信息（host/port/user/database，含密码）：读各服务的生产配置，
  **不要把敏感值复制进本文件或对话记录**：
  - cronjob_prod 库：`app/projects/cronjob/config/config-production.yaml`（postgres_gorm.data_sources）
  - phoenixA_prod / security_prod 库：`app/projects/phoenixA/config/config-production.yaml`（postgres_gorm.data_sources）
- 数据库机自带 psql；注意本地 peer 认证会失败，必须 `psql -h 127.0.0.1`。
- `chaos_admin_prod` 只能连 `cronjob_prod`/`phoenixa_prod`（pg_hba 映射，见项目记忆）。
- 在 72 宿主机上用 `docker ps` / `docker logs <容器>` 查看各服务。
- 紧急排查时可优先走 72 宿主机上的服务 API（如 `curl http://127.0.0.1:8082/api/v1/runs/{id}`），
  无需数据库凭证即可拿到 run 状态/错误信息；日志在容器内
  `/app/logs/artemis.log`（artemis 结构化 JSON 日志，docker logs 只有 SDK stdout）。

## 1. Run 状态机（先建立心智模型）

```
cronjob 到点触发
  -> POST target_service(artemis) HTTP 200
  -> run = CALLBACK_PENDING, 记录 callback_deadline = start + callback_timeout_sec
  -> artemis 执行完毕 POST /api/v1/runs/{id}/callback
  -> SUCCESS / FAILED
特殊情况:
  - RunScanner (30s tick) 发现 deadline 过期 -> FAILED_TIMEOUT
  - artemis 内部 orchestrator: parent plan -> children，child 结果汇总后 parent 回调
  - SKIPPED / CONCURRENT_SKIP / OVERLAP_SKIP / RETRYING / CANCELED 等由策略产生
```

**关键判断**：卡在 `CALLBACK_PENDING`（"待回调"）≠ cronjob 出问题。绝大多数情况是
**artemis 侧任务挂住或死掉，没有回调**。先别动 cronjob。

## 2. 排查流程总纲

按顺序执行，每步都有明确产出：

| 步骤 | 动作 | 产出 |
|------|------|------|
| 1 | 定位 run 记录（UI 或 SQL） | run id、task id、status、start_time、deadline、trace_id |
| 2 | 按 status 分类（见 §3） | 故障域初判（cronjob / artemis / phoenixa / SDK） |
| 3 | 用 trace_id 串日志 | 定位挂住的代码位置 |
| 4 | 必要时 py-spy 线程转储 | 实锤线程卡在哪一行 |
| 5 | 修复 + 补测试 | 代码级修复，不止重启 |
| 6 | 记录新故障模式 | 更新本 skill §7 |

## 3. 按 status 分类定位

### 3.1 CALLBACK_PENDING（待回调）/ 一直 RUNNING

1. 查 run 详情（SQL 或 UI）：
   ```sql
   SELECT id, task_id, status, scheduled_time, start_time, end_time,
          attempt, trace_id, callback_deadline, error_message
   FROM task_runs WHERE id = <run_id>;
   ```
2. 看 `start_time` 与 `callback_deadline`：deadline 未到说明还在等；已过 30s 仍 PENDING
   说明 RunScanner 未生效或 run 已被标记 FAILED_TIMEOUT（查 updated_at）。
3. 用 `trace_id` 查 artemis 容器日志：
   ```bash
   docker logs artemis 2>&1 | grep '<trace_id>'
   ```
   - 日志停在 SDK 调用入口 -> 大概率 §7.1 SDK 全局锁泄漏 / 网络挂住。
   - 日志显示执行完成但没有回调 -> 检查回调 URL 网络与 cronjob /callback 路由。
4. 日志不够时，py-spy 转储（容器无 CAP_SYS_PTRACE，用 helper 容器）：
   ```bash
   docker run --rm --pid=container:artemis --cap-add=SYS_PTRACE \
     artemis:<当前版本> sh -c 'pip install -q py-spy; py-spy dump --pid 1'
   ```
   看主工作线程卡在哪个文件哪一行（本次事故卡在 `download_info_data.py:3287`
   的 `self.lock.acquire()`）。

### 3.2 FAILED / FAILED_TIMEOUT

- `error_message` 通常已给出原因。常见：
  - `security not found for con_code=...`：退市/过期证券落库被 PhoenixA 拒绝
    -> 任务参数加 `current_only: true`（过滤 OUTDATE + 注册表外证券）。
  - 上游数据源断连/超时 -> 看重试与断路器是否生效。
- 用 trace_id 串 artemis 日志确认完整错误链。

### 3.3 任务没被触发（没有新 run）

1. task 是否 ENABLED？`SELECT id,name,status,cron_expr FROM tasks WHERE id=<id>;`
2. **timestamp without time zone 陷阱**：`task_runs` 时间列为 `timestamp without tz` 且
   容器 TZ=Shanghai，若写入/读取时区不一致会"读回快 8h"，dedup 撞旧 run 导致漏触发。
   排查时对比 DB 原始时间与容器内 `date` 输出。
3. 查 scheduler 日志确认 tick 是否命中。

### 3.4 回调了但状态没变

- 检查 artemis -> cronjob 的回调请求（response_code / response_body 落在 run 记录里）。
- 4xx/5xx 说明回调契约不匹配（参数、URL、认证）。

## 4. 数据库排查脚本（在 35 数据库机上，凭证见 cronjob/phoenixA 的 config-production.yaml）

```bash
# 通过 psql 查询（-h 127.0.0.1 必须，peer 认证会失败）
psql -h 127.0.0.1 -U <user> -d cronjob_prod -c "SELECT ..."
```

常用查询：

```sql
-- 某任务最近 runs
SELECT id, status, scheduled_time, start_time, end_time, attempt, trace_id, error_message
FROM task_runs WHERE task_id = <task_id>
ORDER BY scheduled_time DESC LIMIT 20;

-- 当前所有未终态 runs
SELECT r.id, r.task_id, t.name, r.status, r.start_time, r.callback_deadline
FROM task_runs r JOIN tasks t ON t.id = r.task_id
WHERE r.status NOT IN ('SUCCESS','FAILED','FAILED_TIMEOUT','CANCELED','SKIPPED',
  'FAILURE_SKIP','CONCURRENT_SKIP','OVERLAP_SKIP')
ORDER BY r.start_time;

-- 某时间窗内失败分布
SELECT status, count(*) FROM task_runs
WHERE start_time > now() - interval '24 hours' GROUP BY status;
```

## 5. 日志串联技巧

- 每个 run 都有 `trace_id`（run 记录里有），跨容器 grep 这个 ID 是最快路径：
  ```bash
  docker logs cronjob 2>&1 | grep '<trace_id>'
  docker logs artemis 2>&1 | grep '<trace_id>'
  ```
- artemis 结构化日志是 JSON 单行，可直接 `| python3 -m json.tool` 或 jq 展开。
- orchestrator parent/child：parent trace_id 下会有 children 的执行日志，逐个 child
  排查哪个卡住。

## 6. 修复原则

1. **代码级优先**：不要只重启服务。定位到根因后写补丁 + 单测
   （例：`artemis/core/sdk/amazing_data_patch.py` 修复 SDK 锁泄漏，配
   `tests/test_amazing_data_patch.py`）。
2. **重启是止血不是修复**：仅在锁已泄漏、进程内状态无法恢复时重启 artemis。
3. 修复后先本地测试（artemis: `pytest tests/...`；cronjob: 注意 import
   `app/infra/go/application` 的包 go test 有框架级 flag 问题，纯逻辑抽子包测），
   再走 deploy 脚本发布，最后手动触发任务验证全链路。
4. 修复经验沉淀回本 skill §7 和项目 memory。

## 7. 已知故障模式（持续补充）

### 7.1 AmazingData SDK 全局锁泄漏（v1.0.32，2026-08-30 实录）

- **现象**：task 6 (`stock_zh_a_swhy_constituent_weekly`) run 835 卡"待回调"6 小时。
- **根因**：SDK 编译 .pyc 中 `DownloadInfoData.download_*` 用进程级
  `QueryLock.query_lock`（threading.RLock）；重试耗尽后 `raise Exception('查询失败')`
  的路径**不释放锁**。凌晨 1 点 right_issue run 822 泄漏锁后，10 点 run 835 在
  `self.lock.acquire()` 永久挂起 -> 无回调 -> CALLBACK_PENDING。
- **代码级修复**：`artemis/core/sdk/amazing_data_patch.py`
  - OwnerTrackingRLock 跟踪持锁线程，guard 包装每个 `download_*` 方法，
    `finally` 中强制释放本线程遗留的锁级别并打日志；
  - Env* 的 `wait_event.wait()` 加超时（默认 600s），超时抛 QueryWaitTimeout；
  - `amazing_data_sdk.py.__init__` 调 `apply_amazing_data_patches(config)`，
    幂等，可用 `query_wait_timeout` 配置。
- **v0.58.0 起锁模式升级为按 Env 类型分锁**（默认 `per_type_query_locks: true`）：
  全局 `QueryLock.query_lock` 被 NoopLock 中和，每个 `download_*` 方法按其字节码
  引用的 `Env*` 类拿独立 RLock（同类型串行保护共享状态，跨类型并行）。锁在
  wrapper `finally` 释放，结构上不可能再泄漏；排查时 py-spy 若见同类型卡
  `_get_type_lock` 的 `acquire`，说明前一个同类型调用仍在跑或已被超时放弃
  （最长等 `query_wait_timeout` 600s 后自行解除）。设 `per_type_query_locks: false`
  回退旧全局 owner-tracking 模式。
- **快速识别法**：py-spy 转储多个线程都卡在同一 `lock.acquire`，且更早的 run 有
  "查询失败"异常 -> 锁泄漏。
- 不用锁的 SDK 方法（如 `download_industry_base_info`）不受影响，可作为对照。

### 7.2 PhoenixA 落库 400: security not found

- 退市/OUTDATE 证券 con_code 在 PhoenixA 注册表中无对应 security -> 整批 upsert 400。
- 修复：任务参数 `current_only: true`（artemis load_dynamic_parameters 过滤）。

### 7.3 orchestrator 超时语义

- 超时 child 不进 `ThreadPoolExecutor` shutdown(wait=True)，否则父任务永久
  CALLBACK_PENDING（v0.57.1 已修）。排查 parent 卡死时检查这点。

### 7.4 timestamp without tz 漏触发

- 见 §3.3.2。dedup 用时间戳时务必确认容器 TZ 与列类型一致。

### 7.5 py-spy 容器无权限

- 见 §3.1.4 helper 容器法。artemis 容器本身没有 CAP_SYS_PTRACE。

### 7.6 SDK 瞬时空返回：'NoneType' object is not subscriptable（2026-08-31 实录）

- **现象**：task 25 (`STOCK_ZH_A_MARGIN_SUMMARY`) run 894 execute 阶段直接抛
  `'NoneType' object is not subscriptable`，昨天同任务成功。
- **根因**：SDK `download_info_data.py:2741` 对内层查询结果直接下标
  `req_result = req_result[[...]]`，上游偶发返回 None 时是裸 TypeError，
  绕过了"查询失败"异常路径。伴随
  `amazing_data_lock_force_released` 日志属正常（v0.57.1 补丁兜底，无泄漏）。
- **修复**：artemis 侧对 SDK 调用有界重试（stock_zh_a_margin_summary.py）。
- **识别法**：同任务历史成功 + error 是 TypeError 下标类 + 无锁泄漏告警。

### 7.7 批内重复冲突键：ON CONFLICT DO UPDATE cannot affect row a second time

- **现象**：PhoenixA upsert 返回 500 SQLSTATE 21000，整批落库失败。
- **根因**：同一批 rows 里出现两行相同冲突键（如 CNInfo 同日同标题公告重复行、
  多市场同日聚合源）。Postgres 拒绝整个 batch。
- **修复**：artemis post_process 按目标表冲突键折叠去重（保留后见行、计数打日志），
  参见 stock_zh_a_notice.py 与 v0.57.0 global bar batches 的同款处理。

### 7.8 长任务无进度显示 + SDK 全局锁串行（2026-08-31 实录）

- **现象**：多个财务报表任务（cash_flow/income/profit_express/profit_notice/
  dividend/right_issue）同时全量回补，全部"待回调"且进度页看不到任何进度。
- **两层原因**：
  1. `BaseFinancialStatementTask`/`BaseCorporateAction` 是单个 WorkerUnit，
     对全市场 5000+ 证券做**一次阻塞 SDK 调用**，代码里根本没有 progress 上报
     （对比：eastmoney report 按页上报、orchestrator parent 按 child 上报）。
  2. AmazingData 的 `QueryLock.query_lock` 是进程级锁，`download_*` 整批持有。
     py-spy 可见 1 个线程在 `download_cash_flow` 真下载，其余 5 个任务全部
     卡在 `amazing_data_patch.py:62 acquire()` 排队。
- **连带效应**：orchestrator 的 child（180s 超时）会被这批长任务饿死
  （run 901 industry_daily child 在 6 个财务任务启动后 180s 超时失败）；
  超时后被 abandon 的 child 线程仍排在锁队列里，拿到锁后会白白执行已无意义的下载。
- **进度消失**：run 进入终态后 RunScanner `cleanupProgress` 在
  `progress_cleanup_grace_seconds`（默认 60s）后清掉内存进度，属预期行为。
- **方向**：财务任务 orchestrator 化（按 symbol 分片成 child），天然获得
  进度上报、失败隔离和有界重试。

## 8. 验证清单（修复后）

- [ ] 复现命令/单测通过（本地）
- [ ] deploy 脚本发布成功（artemis / cronjob / cthulhu 按改动范围）
- [ ] 手动触发原任务：UI 或
      `curl -X POST http://192.168.31.72:8082/api/v1/tasks/<id>/trigger`（经 nginx 则 8083）
- [ ] 新 run 到 SUCCESS，artemis 日志无锁强制释放告警（有则说明还有泄漏路径）
- [ ] `http://192.168.31.72:8083/cronjobs/runs/active` 正常显示近 3 天 runs
- [ ] 把新故障模式写回本 skill §7
