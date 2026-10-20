# Leto 142 开发部署与切换记录

日期：2026-10-12。状态：开发环境已部署，Atlas / Artemis 已接入；生产服务未切换。

## 服务与入口

- Leto：`http://192.168.31.142:8088/`，独立管理前端、API、隔离 venv 和 user systemd `leto.service`；readiness 200，machine 用户 Linger=yes。
- Cthulhu：`http://192.168.31.142:4200/leto`，development-home 导航已开启，production 默认关闭。
- Atlas 8086：`model_runtime.enabled=true`，所有模型角色经 Leto；开发调用方配置中的上游 key 已移出。
- Artemis 8084：`ai_review.runtime_enabled=true`，model alias 为 `artemis-review`。

原 API 路径全部保留。Artemis 原有 58 个任务代码均保留；重启加载 142 已有较新代码后总注册数为 86，新增项不是本次 Leto 添加的业务任务。未修改、重启或切换 72 生产服务。

## 数据库与 SSL

35 上独立 database `leto`，`leto_dev` / `leto_prod` schema，分别设应用和迁移角色。本次仅 dev 服务表迁移和 dev 业务接入。应用 `leto_dev` 可使用 dev schema、无 CREATE 权限、不可使用 prod schema；迁移角色独立。

用户明确批准后，pg_hba 仅追加：

```text
hostssl leto leto_dev,leto_dev_migrator 192.168.31.142/32 scram-sha-256
```

备份 `/etc/postgresql/16/main/pg_hba.conf.leto-20261012T131549`。规则无 error 后执行 `pg_reload_conf()`；未重启 PostgreSQL，未增加 72 / prod 的网络规则。两个 dev 身份实测 TLSv1.3，连接串强制 `sslmode=require`。最初的网络阻塞已解决，未使用隧道绕过。

## 模型边界与追踪

Atlas 的 extraction、sampling、agent/query、实体消歧/聚类和 crosswalk 在 runtime 构造入口统一使用 Leto。MinIO、解锁、解析/OCR/分段、prompt、业务 validator、缓存及 PhoenixA 持久化仍由 Atlas 完成；业务拒绝后的模型切换与 Pydantic 重试保留。

正式/自由抽取将业务 `ExtractionRun.id` 作为 Leto `client_reference`，最终实际模型写回原 `model_id` 字段；尝试链保留在 Leto，可从管理页或 `/admin/api/runs?client_reference=...` 关联。未新增 PhoenixA 数据库字段。

Artemis 保留匿名证据、经营 prompt 和外部业务响应；模型执行、结构校验/一次格式修复和计量在 Leto。原 provider / requested_model / routed_model / review / format_repaired 字段保留，增加 runtime_run_id。

现有 `192.168.31.170:11434` Ollama endpoint 不可达。保留为首选，两个 Ollama 角色在不可达时回退到已验证的 `openrouter-free`；该策略未应用生产。开发实测实际模型包括 `dots-studio/dots-3-note-preview:free` 与 `nvidia/nemotron-3-super-120b-a12b:free`。

未发送请求的连接失败以 `token_source=not_sent` 记零 token 并释放预留；已发送但结果/用量未知的超时或 worker 丢失保留预留及租约，不报成零。幂等防止重复逻辑 run 和结果提交，但不承诺上游 exactly-once 计费。

## 私密文件

142 的 `/home/machine/.local/share/leto/` 为 0700，秘密文件 0600：

- `config.yaml`：9 个 model alias，按实际 key/GPU 合并为 4 个 slot。
- `secrets.env`：运行 DSN、加密 key、provider secret、service/admin token；不含迁移 DSN。管理员登录使用 `LETO_ADMIN_TOKEN`，不要复制整个文件到前端、聊天或 Git。
- `database.env`：开发应用与迁移 DSN；生产账号密码只留在 35 私密目录。
- `callers/atlas.env` / `callers/artemis.env`：分别只含自己的 service token，支持普通重启时读取。
- `callers/*-before.yaml`、`*-before.json`：配置与进程回滚快照。最初代码备份在 checkout `.leto/backups/20261012T003406`，API 基线在 `.leto/cutover`。

## 验证

- Leto 全套 PostgreSQL/API：23 项通过，覆盖幂等、共享并发、预算、失败/超时终态、取消、fencing、权限隔离、PDF、SSE、map/merge、业务引用和 429 合同。
- Atlas 相关回归：75 项通过；Artemis 模型与公司质量回归：39 项通过。
- Cthulhu development-home 构建通过；Leto JavaScript 检查、页面/CSS/JS HTTP 和管理 API 鉴权通过。
- 真实模型：Atlas 结构化角色、调用方解析的合成 PDF、Artemis 匿名空证据解读成功，实际模型与 provider usage 可查。
- 切换后 Atlas `/api/v1/atlas-kg/query` 完整规划/回答链 200，原 Artemis `/bi/securities` 200，经营分析 config 200。
- 隔离 worker 进程崩溃：provider 请求仅 1 次，恢复为 `WORKER_LOST_USAGE_UNKNOWN`，无自动重放，旧 fencing token 结果被拒绝；合成 run 已清理。
- 隔离 systemd 实例 A→B→A 回滚恢复前一界面版本，正式 Leto 未重启；审计 unit 已停止并移除。

私密元数据报告：`worker-recovery-audit.json`、`deployment-rollback-audit.json`、`cutover-verification.json`、`final-api-smoke.json`。文档不保存业务正文。

浏览器视觉验收未完成：管理员策略拒绝访问 142，未换浏览器或走其他方式绕过。构建、语法、静态 HTTP 和管理 API 验证不等于浏览器交互/布局验收。

## 部署与回滚

仓库根目录执行：

```sh
python deploy/scripts/deploy_leto.py --python /usr/local/bin/python3
python deploy/scripts/deploy_leto.py --rollback
python deploy/scripts/deploy_leto_callers.py --service atlas
python deploy/scripts/deploy_leto_callers.py --service artemis
python deploy/scripts/deploy_leto_callers.py --service atlas --rollback
python deploy/scripts/deploy_leto_callers.py --service artemis --rollback
```

Leto 使用不可变 release、独立 venv、完整 `requirements.lock`、pip check、启动前测试和 readiness。网络下载异常时可用核对版本/平台的离线 wheelhouse；142 有 31/31 个锁定 wheel 和哈希清单。安装/检查失败不切换服务。`--service-name leto-rollback-audit` 支持隔离回滚验收。

调用方脚本先检查活动任务及候选 registry，再只 graceful stop 指定进程，不启动带业务恢复 hook 的第二个 live 实例。健康/API 验证失败恢复配置与原启动环境，不强制杀死未排空的原进程。Leto 出错不自动旁路直连 provider。

首次失败测试曾在异常栈带出新建 dev migrator 密码；已撤销轮换，后续 traceback 收紧。未变更既有业务账号密码。源码、测试、脚本和文档在本地及 142 按明确路径 git add；私密配置、缓存、venv 和用户原有 tmp.py 不加入 Git。
