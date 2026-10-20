# Leto 模型运行服务

Leto 为 Atlas、Artemis 提供独立的模型执行、持久队列、共享凭证限额和用量账本。业务输入准备、prompt、业务校验和业务持久化继续属于调用方。新服务没有 MinIO、PhoenixA 或财务数据库凭证。

## 运行合同

- `POST /v1/runs`：Bearer 服务凭证，必需 `Idempotency-Key`。JSON 文本/结构化输入；PDF 使用 multipart `metadata` 和 `document`。
- `delivery=sync` 返回最终结果，失败返回带 `run_id` 的错误；`async` 返回 202，通过 `GET /v1/runs/{id}` 查询。
- `GET /v1/runs/{id}/events`：元数据 SSE，支持 `Last-Event-ID`；不输出模型 token 或业务正文。
- `POST /v1/runs/{id}/cancel`：停止排队或阻止后续阶段，已经发出的模型请求可能继续计费。
- 管理功能统一位于 Cthulhu `/leto`；Leto 不再提供独立网页。`/admin/api/{models,callers,runs,summary}` 无需管理员凭证，返回模型、限额及运行元数据，不解密业务结果。
- `/health/live`、`/health/ready`；`/docs` 为当前 OpenAPI 合同。

成功结果包含 `result`、`model_execution.actual_model`、身份来源、所有 `attempts` 和累计 `usage`。未知费用为 null；缺失 provider usage 时保留估算 reservation 和来源，不把它冒充实际消耗。不同调用方不能读取、取消彼此的运行。

每个请求声明 `operation`、准备好的 `input`、`instructions`、`model_preferences`、deadline 和有界 `max_attempts`。`text_chunks` 的顺序和 `merge_prompt` 必须由调用方提供；`max_attempts` 是整个 run 的上限，需覆盖 map、merge 及可能的重试。服务只检查 JSON/JSON Schema，拒绝远程 Schema 引用与请求提供的模型 endpoint。

## 数据库与秘密

PostgreSQL database 为 `leto`；开发 `leto_dev` schema，生产 `leto_prod` schema。应用角色分别同名，仅可操作自己 schema 中的表。`leto_dev_migrator`、`leto_prod_migrator` 负责迁移，运行进程不使用迁移角色。

`LETO_DATABASE_URL`、`LETO_PAYLOAD_KEY`、`LETO_ATLAS_TOKEN`、`LETO_ARTEMIS_TOKEN` 和上游 secret 引用通过私密 EnvironmentFile 注入。142 的文件放在 `/home/machine/.local/share/leto/`，权限 0700/0600；生产数据库口令仅保留在 35 的同名私密目录中。不要打印、提交或复制到前端构建产物。

原始请求和结果以 Fernet 加密；请求在终态删除。事件保留 7 天，run/attempt 明细保留 90 天；数据库备份也必须保护。首次版本不提供原文调试采样。保留同一环境的 payload key 才能恢复未完成任务和解密历史结果；轮换时应先排空队列并采用显式数据迁移。

## 部署与回滚

142 不依赖 Docker。从仓库根目录执行：

```sh
python deploy/scripts/deploy_leto.py --python /usr/local/bin/python3
python deploy/scripts/deploy_leto.py --rollback
python deploy/scripts/deploy_leto_callers.py --service atlas
python deploy/scripts/deploy_leto_callers.py --service artemis
```

部署脚本默认维护 `leto.service`，创建不可变 release、隔离 venv，按完整 requirements.lock 安装并 pip check，可用核对版本/平台的离线 wheelhouse，先运行协议/adapter 测试，再切换 current 软链接并检查 readiness。失败自动恢复上一 release；首次部署失败停止新服务。迁移必须单独执行，以免误用运行角色：

```sh
cd app/projects/leto
# 从私密 database.env 注入迁移角色的连接串到 LETO_DATABASE_URL，再执行：
.venv/bin/python -m leto.main -c /home/machine/.local/share/leto/config.yaml --migrate
```

`deploy/scripts/provision_leto_database.py` 创建 Leto 专属 database/schema/角色；不会修改其他数据库或自动扩大 pg_hba 白名单。PostgreSQL 的网络规则应单独审查。用户 systemd 服务需要保持登录会话或启用该用户 linger；部署环境必须核验重启后的启动方式。

Docker 版本见 `deploy/docker/docker-compose/leto.yaml`。配置应绑定 `0.0.0.0`，容器外默认仅暴露 loopback，前置 HTTPS 网关应终结 TLS。Docker 的镜像切换与数据库迁移需分开执行。

## 调用方迁移

Atlas：`model_runtime.enabled=true`，配置 Leto URL/token 引用；所有 extraction、sampling、agent/query、实体消歧与 crosswalk 使用 `LetoModelClient`。PDF 解析/OCR、分段、merge 语义、业务校验与验证失败后的模型切换保留在 Atlas。启用后不构造 provider 客户端或 KeyPool；原配置保留 model 名称/能力描述，但开发运行配置中的上游明文 key 应移出。

Artemis：`ai_review.runtime_enabled=true`，保留匿名证据构造和经营 prompt；Leto 负责 provider 调用、一次格式修复和计量。原业务响应中的 provider、requested_model、routed_model、review、format_repaired 继续存在，并增加 runtime_run_id。旧路径仅作可控回滚，不在 Leto 出错时自动直连绕过治理。

激活前必须通过调用方回归、真实 provider 小样本、数据库权限与故障测试。开发和生产均已接入 Leto。Cthulhu `/leto` 直接呈现管理功能，通过同源 `/leto-runtime/` 代理 API，无登录或管理员凭证输入。

## 验证与限制

`pytest tests/test_contracts.py tests/test_provider.py` 不使用网络模型。设置私密 `LETO_TEST_DSN` 后运行完整测试，集成测试覆盖 PostgreSQL 原子幂等、共享 key 并发、预算预留、fencing、取消及交互保留容量，清理自己的测试 run。

幂等只能保证服务端复用逻辑任务和阻止重复提交结果。worker 崩溃时无法证明上游没有执行或计费，所以 `WORKER_LOST_USAGE_UNKNOWN` 会终止任务，保留用量未知和租约，不自动重放。未知请求的并发租约保留到原 deadline + 60 秒；这不是上游停止执行的保证，超过该期限仍在执行的极端情况需要运维对账。

Provider、多个 Key、模型名称及 Key 限额可在 Cthulhu `/leto/providers` 管理，配置存放在私密 YAML 文件，不写入运行数据库。质量反馈、价格对账、一年聚合归档、embedding/rerank 和开放式工具 Agent 留在后续迭代。


142 开发环境已接入，完整验收见部署记录。调用方切换和回滚使用 deploy_leto_callers.py，先排空并检查任务注册；各调用方只读自己的私密 service token 文件。Atlas 业务 run ID 与 runtime client_reference 关联，最终实际模型写回业务 model_id。管理 API/页面支持业务运行引用筛选。

Leto/Cthulhu 后续小版本使用 `deploy/scripts/release_leto_ui.py` 构建、验证并仅更新运行服务和前端；不重启 Atlas、Artemis 或其他业务服务。

## Provider 配置文件

Cthulhu 的 sidebar 提供 `/leto/runs`、`/leto/providers`、`/leto/models`、`/leto/usage`。
Provider 配置默认为运行配置旁的 `catalog/providers.yaml`，也可由 `LETO_CATALOG_FILE` 指定。
生产容器仅对 `/run/leto/catalog` 开放写入，其他根文件系统及基础配置保持只读。
目录权限0700，当前文件和上一个有效备份均为0600；生产目录归容器 UID10001 所有。
已有环境变量 key 引用保持不变，新建/轮换的 key 保存在该私密文件中，管理 API 只返回掩码。

`GET/PUT /admin/api/providers` 使用 revision 乐观锁；有 QUEUED/RUNNING 时保存返回409，不会中途切换。
保存会校验完整配置、原子替换文件并在当前进程生效，不重启业务服务。
默认将 Provider 的全部启用 Key 共享给模型，也可为模型限定 Key 子集。
既有模型别名及调用方授权必须保留；Key ID 保持稳定以延续配额与用量记录。
进程启动会恢复文件配置；手工修改文件后，可在页面重新加载并保存应用，或单独重启 Leto。
首次未保存前，页面从基础配置导入既有 Provider/Key/模型，不改变现有调用。
