# Hermes 周期研究

独立服务把分层研究 prompt、实际 Hermes 执行、可复核 JSON 产物和 Chaos CronJob 串成一条周度流程。Leto 保留，Hermes 不依赖 Leto。首期研究清单由 `prompts/v1/manifest.json` 管理。

## 行为

- 时间统一为 `Asia/Shanghai`。默认研究最近一个已经完整结束的 ISO 周，例如 2026-10-27 执行时使用 `2026-W43`，区间 10-19 至 10-25。报告生成时间与数据统计/发布日期分开保存。
- 一个服务进程、一个后台 worker，按 manifest 顺序运行。`depends_on` 是必需的研究输入；`optional_depends_on` 失败时记录上下文缺失，仍开展独立研究。数据不足报告可以通过结构检查，但显式显示 `data_incomplete`。
- 每个任务启动真正的 Hermes CLI，传入分层 prompt、完整 JSON Schema、精确周期、已完成的上游结果和上期同主题报告，要求写入独立目录中的 `report.json`。CLI 使用 `--format stream-json`，归档其真实 `tool_use/tool_result` 回调、session ID 和 token 统计；模型在正文中自述“已联网”不算工具证据。没有成功工具回调的报告只能标为数据不完整。
- 默认每项最多两次尝试，单次最多 2400 秒；限流至少退避 120 秒。每次尝试均保留日志和原始输出。进程崩溃后恢复队列，完成的任务不重跑；最后一次执行中断时最多额外恢复一次，并优先复用带有正常退出证据的已有文件。
- 免费模型每日额度耗尽时进入 `waiting_quota`，保存 `resume_after`，普通两次失败预算不会被这次暂停消耗。队列在下一 UTC 日 00:05 后重新读取实际额度，再继续原来的 ISO 周研究。worker 不会阻塞睡眠一天。使用 Hermes 原会话 `--resume` 保留已取得证据；若无法取得会话 ID，新执行会读取原 partial 文件及真实工具证据。每次实际执行用独立序号归档，不覆盖前一天日志。
- 同一个完整周、prompt/Schema 和 topic 计划重复触发会返回同一个研究 run。明确重新研究需 `force: true` 及 `reason`，使用新 run ID，保留原来报告。
- 普通失败会把精确校验错误、原 report 路径和原执行证据送给下一次尝试。已有完成会话的文档校验失败优先沿原 session 修复，保留实际取得的证据，不为一个 JSON 错误从头重复研究；仍受两次普通尝试上限约束。
- JSON、必需字段、周期日期、生成时间、来源 ID 引用、未来事实日期、六项状态汇总及支持的算术会由程序校验。支持 `pct_change`（`inputs: {current, previous}`），以及 `add/subtract/multiply/divide`（有顺序的 `inputs` 数组）。任意 `formula` 字符串不会执行；不支持的计算明确标记未复算。
- 报告周期接受 `开始日期/结束日期` 或 `start_date/end_date`，均必须与调度的完整 ISO 周完全一致；同时出现中英文时不得冲突，提供的 `period/iso_week` 也必须匹配。Schema 中声明日期 pair，运行时继续检查真实周期，不以隐藏语言约定拒绝同一日期事实。
- 服务端对最多 15 个来源 URL 并发检查，整体预算 40 秒，重定向和单来源时间均受限。公共来源检查遵循 runtime 的 HTTP/HTTPS 代理环境；内部 CronJob 回调始终直连。`program_link_check` 只证明 HTTP 可达性，不能证明页面支持具体数字或结论。来源内容和数值核验仍需结合 Hermes 的执行记录和原始出处人工审阅。服务不会将 HTTP 200 升格为数据已核验。

## 存储

复用配置中的研报 bucket，不创建新 bucket；只能写入 `agent_research/` 前缀。

```text
agent_research/prompt/v1/manifest.json
agent_research/prompt/v1/p0/standard.json
agent_research/prompt/v1/...                         # 产业、个股、大盘和 Schema JSON
agent_research/research_report/2026-W43/manifest.json
agent_research/research_report/2026-W43/runs/<run_id>.json
agent_research/research_report/2026-W43/<category>/<topic_id>/<run_id>/report.json
agent_research/research_report/2026-W43/<category>/<topic_id>/<run_id>/ledger.json
agent_research/research_report/2026-W43/<category>/<topic_id>/<run_id>/calculations.json
agent_research/research_report/2026-W43/<category>/<topic_id>/<run_id>/judgments.json
agent_research/research_report/2026-W43/<category>/<topic_id>/<run_id>/attempts/<n>/execution.json
agent_research/research_report/2026-W43/<category>/<topic_id>/<run_id>/attempts/<n>/prompt.json
agent_research/research_report/2026-W43/<category>/<topic_id>/<run_id>/attempts/<n>/raw_report.json
agent_research/research_report/2026-W43/<category>/<topic_id>/<run_id>/attempts/<n>/validation.json
```

Schema 不通过或执行失败的原始结果保存在 `attempts/` 中，不发布成功的 `report.json`。报告 envelope 包含运行标识、模型、prompt/Schema 校验和、中文研究内容、验证结果及辅助文件路径。完整会话日志和 query 文件另外保留在研究数据卷中；归档日志至多保留最后 2MB，并注明截断。

SQLite 队列放在容器宿主的独立本地持久目录或 volume，**不能放到 NFS**，避免 SQLite 文件锁语义失效。Hermes 配置、会话、工作目录和研究文件使用生产机的独立数据目录。MinIO 中的周清单和每次 run 清单用于归档，运行中队列和 callback outbox 以持久 SQLite 为准；保留并备份此目录。

## 配置与启动

配置文件路径由 `HERMES_RESEARCH_CONFIG` 指定，默认 `/run/hermes-research/config.json`。运行时配置私密挂载，不进 Git 和镜像。

```json
{
  "minio": {"endpoint": "minio:9000", "access_key": "", "secret_key": "", "secure": false, "bucket": "existing-report-bucket"},
  "manifest_key": "agent_research/prompt/v1/manifest.json",
  "db_path": "/var/lib/hermes-research/research.sqlite3",
  "workspace": "/data/research",
  "hermes_command": ["hermes"],
  "model": "nvidia/nemotron-3.5-super-vl:free",
  "api_token": "",
  "cronjob_base_url": "http://192.168.31.72:8082",
  "max_attempts": 2,
  "item_timeout_seconds": 2400,
  "retry_seconds": 30,
  "verify_source_urls": true,
  "quota_enabled": true,
  "quota_url": "https://openrouter.ai/api/v1/key",
  "quota_key_env": "OPENROUTER_API_KEY",
  "quota_min_remaining": 1,
  "quota_reset_buffer_seconds": 300
}
```

`MINIO_ACCESS_KEY`、`MINIO_SECRET_KEY`、`HERMES_RESEARCH_API_TOKEN` 可覆盖配置中的私密值。Hermes 自己从独立配置和环境读取 OpenRouter key；此服务不会打印 key。

额度检查使用 OpenRouter 的只读 `/api/v1/key`，仅保留 `data.free_model_daily_requests` 的 `used/limit/remaining` 和检查时间；不保存账户标签、余额或完整响应。该计数属于当前 UTC 日，按 [OpenRouter Limits 官方说明](https://openrouter.ai/docs/api_reference/limits) 处理，不能按北京时间午夜重置。免费额度可能在同账户的多个 key 间共享，增加 key 不等同于扩容。额度端点暂时不可达时明确记录未知；普通 RPM/供应商 429 仍走有限短退避，只有已确认每日额度耗尽才跨天等待。不会切换模型或缩短研究轮次来赶完。

Hermes gateway 不接受 CLI `--run-budget` 和 `--no-restore-cwd`。运行预算由 Hermes `agent.run_budget_seconds` 与外层子进程 timeout 控制；query/report 使用绝对路径，原会话恢复时保留 gateway 的冻结 cwd。

关闭 CLI 只会 detach，不能证明 gateway 中的研究停止。因此超时、配额中断和停止服务时，应用使用 Hermes 自带 Python 运行独立 `gateway_control.py`，只发现既有 owner，调用官方 `session.resume` 取得 execution generation，再 `session.interrupt`，等待 `running=false` 且无 pending/prompts，最后终止 CLI。控制结果归档在 execution 中。不修改 Hermes core，不通过控制 helper 启动新 owner 或提交模型任务。无法确认停止时持久化 `control_pending` 并停止后续模型执行；健康信息的 `needs_attention` 与研究状态明确提示需要处理，不能用无限普通重试绕过这一保护。

```sh
python -m pip install -r requirements.txt
python -m uvicorn hermes_research.api:app --host 0.0.0.0 --port 8090 --workers 1
python -m hermes_research.manage seed --prompts prompts/v1
```

已有正常完成的真实研究只因验证器契约问题失败时，可先受控停止 worker，再离线重验，避免重新消耗模型额度：

```sh
python -m hermes_research.manage revalidate \
  --run-id RUN_ID --topic-id TOPIC_ID \
  --report-path /data/research/RUN_ID/TOPIC_ID/attempt-2/report.json \
  --execution-path /data/research/RUN_ID/TOPIC_ID/attempt-2/execution.json \
  --reason '说明此次验证器修复和重验原因' \
  --source-review-json /data/research/_ops/source-review.json
```

此命令必须取得与 worker 相同的独占 flock；worker 活跃时拒绝操作。仅接受同 run/topic 原目录中 `exit_code=0`、未超时的执行，核对冻结 prompt/Schema 哈希、原始归档 report 字节与执行证据，再使用该 run 已冻结的 Schema 和当前验证器走同一个 publish 路径。原失败、原始 JSON 和旧 validation 保留，新增独立 repair receipt，其余 item 不变，不调用模型。重启恢复保留当前 session ID、partial 文件及旧执行证据；已完成的本地执行可直接重用。

可选 source review 格式为 `{"source_reviews":[{"source_id":"S8","verification_status":"仅搜索摘要","reason":"真实执行证据仅支持搜索摘要","evidence_ref":"原生工具证据对象路径"}],"manual_review":["研究者候选阈值，尚无预先定义或回测证据"]}`。只允许已有来源的核验状态严格降级，拒绝升级、未知来源及数字或其它字段修改。发布副本保留 `model_claimed_verification_status` 并增加 `数据质量审计.执行证据复核`，原 raw 字节不变；发布质量明确为 `data_incomplete`，不能把程序检查当作独立数值审计。

Seed 上传全部 JSON，最后发布 manifest。每次 run 接受时把具体 prompt 和 Schema 内容固定进队列，执行时不会因中途更新文件改变研究规则。修改 prompt 后需重新 seed；发布策略由部署流程控制。

## API 与调度

浏览器只需要读取：

- `GET /health/ready`
- `GET /api/v1/research/periods`
- `GET /api/v1/research/periods/{period}`
- `GET /api/v1/research/reports/{run_id}/{topic_id}`

内部写操作需要独立 Bearer token，不提供给浏览器，也不经公开的只读反向代理开放：

- `POST /internal/api/v1/research/runs`：直接 JSON 为 `{}`，也可指定已完成的 `period`、`topic_ids`，或明确重跑的 `force/reason`。
- `GET /internal/api/v1/research/runs/{run_id}`：查看运行和回调状态。

现有 CronJob 的请求 envelope 为 `{meta:{run_id,task_id,exec_type,callback_endpoints},body:{...}}`。建议创建一个 `ASYNC` 周度任务，由服务依次执行所有选题，HTTP 接受后返回 202，全部完成后回调。当前生产 `callback_timeout_sec: 514800`，为免费额度跨天恢复预留近六天时间；周度任务禁止重叠。重复调度绑定同一研究 run，但各调度 run 分别完成回调。

`ASYNC` 发送进度和最终回调；只有 `LONGRUN` 会发 heartbeat 并响应调度器停止请求。callback URL 使用配置中的固定 CronJob base URL 和绑定的整数 run ID，不使用外部请求传入的任意目标 URL。最终回调持久化至 outbox，暂时失败时持续重试。如果服务端已记录完成但 HTTP ACK 丢失，只读查询该调度 run，核对终态、研究 run ID/周期或完全一致的失败消息后才确认送达，避免 ASYNC 的非幂等回调造成永久重试。任何必需报告失败或跳过都会使调度任务失败，成功产出的独立报告仍可阅读。

## 验证

在项目目录执行 `python -m pytest -q`。测试使用生产所用 JSON Schema，覆盖真实 subprocess 文件输出契约、鉴权/幂等、ISO 跨年、字段和来源审计、确定性计算、依赖失败后的独立研究、重启恢复、上一期上下文以及回调重试。它们不访问模型和生产 MinIO；生产实跑是另外的验收环节。


Published input review: `GET /api/v1/research/reports/{run_id}/{topic_id}/prompt` returns the exact archived query and its frozen layered documents, with byte and canonical JSON hashes. Current templates never replace historical inputs. Production templates are versioned under `agent_research/prompt/v1.1`; the original v1 remains available.

Independent content corrections use `deploy/scripts/prepare_hermes_research_revision.py` with the worker stopped and its exclusive lock. The command validates original execution/session/model/raw bytes, archives the review request and source snapshot, and prepares an idempotent new run without model calls. Starting the existing worker separately resumes the three original sessions. Original runs and report objects remain available; this command does not enable the weekly scheduler or bind a duplicate callback.


## Leto turn artifacts

The unified deployment loads the private Leto artifact credentials from
`/home/machine/data_volume/hermes/leto-artifacts.env`. Provision this file before
starting the Compose service. Set `LETO_ARTIFACT_MINIO_ENDPOINT` to the S3
host and port, `LETO_ARTIFACT_MINIO_SECURE` to `1` for HTTPS or `0` for
HTTP, and populate `LETO_ARTIFACT_MINIO_ACCESS_KEY` and
`LETO_ARTIFACT_MINIO_SECRET_KEY` for the Leto service identity. Give the identity
bucket-location access and object read, write and multipart-upload permissions
under `leto/runs/*`. Keep the bucket private.

Hermes writes deliverables to `output/` in the temporary turn workspace.
Leto publishes regular files from that folder to
`leto/runs/<run-id>/<filename>` and serves downloads through the workbench API.
Markdown files can be previewed in the conversation. Existing scheduled research
continues to archive its own prompt and report records through its research store.
