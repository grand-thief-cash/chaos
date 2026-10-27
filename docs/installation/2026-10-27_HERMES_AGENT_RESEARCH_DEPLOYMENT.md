# Hermes 周期研究服务部署

本次在 142 的 `/home/machine/projects/chaos` 开发，制品送到 72 构建和运行。生产容器名为 `hermes`，独立于现有 Leto。用户已确认持久目录采用 **72** 的 `/home/machine/data_volume/hermes`；35 机器不新增共享盘、导出或服务。

## 固定源码与运行环境

Hermes 使用本地源码安装对应的提交 `cf4f3a7396814ffcaef69d9af09f7cfdade3ddbe`，来自 `NousResearch/hermes-agent`。从 Git 提交打包，未包含本地会话、实验报告或凭据。源档案 SHA256：`db7f3b6522afbb05e97286d111318f0d6de796faacb3c845e18d6b6fed856df9`；142 缓存为 `/home/machine/.cache/chaos/hermes/hermes-source-cf4f3a739681.tar.gz`。

Hermes 官方 PM 根据 `pm/lock.json` 校验、安装 Python 3.14.7、uv 0.12.3 和运行工具；Python 依赖按源码 `uv.lock` 冻结安装，并通过官方离线 assembler 生成 CLI 运行制品。研究应用使用独立 `/opt/research/.venv` 与完整 `requirements.lock`，不会修改 Hermes 的依赖环境。上游代码不作修改；更新 Hermes 必须重新固定提交、归档、构建和实测。

构建入口：`deploy/docker/dockerfile/Dockerfile-hermes-runtime`、`assemble_hermes.py` 与 `Dockerfile-hermes`。初始系统基础镜像沿用生产已有 `python:3.11-slim`，应用实际使用 PM 的 Python 3.14.7。Node 的系统依赖 `libatomic1` 与抓取工具 curl/git 在构建时安装。

Hermes 单次执行使用 `hermes chat --query-file ... --quiet --provider openrouter --model nvidia/nemotron-3.5-super-vl:free --toolsets web,terminal`，由应用追加最大轮数及 `--format stream-json` 保留原生工具事件。该版本的 gateway 路径不接受 CLI `--run-budget`；运行预算设置在 `home/config.yaml` 的 `agent.run_budget_seconds`，应用另外实施子进程超时。结果读取当前研究工作目录的 `report.json`，不会将命令行进度误作 JSON 报告。

免费联网分开配置 `web.search_backend: ddgs` 与 `web.extract_backend: firecrawl`，允许上游 keyless 免费层。DDGS 仅提供搜索，不能作为网页提取器。源码中的免费后端机制可能受限流或网站访问限制；实际失败必须留在审计字段内。

## 生产文件与网络

部署目录为 `/home/machine/docker_deploy/hermes`，生产 compose 文件名为 **dockers-compose.yml**。仓库模板是 `deploy/docker/docker-compose/hermes.yaml`。

| 72 主机路径 | 容器路径 | 用途 |
| --- | --- | --- |
| `data_volume/hermes/config.json` | `/run/hermes-research/config.json` | 私密应用配置，只读 |
| `data_volume/hermes/runtime.env` | env_file | OpenRouter 凭据与出站代理，0600 |
| `data_volume/hermes/home` | `/data/hermes` | Hermes 配置、会话、日志与网页证据缓存 |
| `data_volume/hermes/research` | `/data/research` | 每项研究 prompt、输入、执行日志与输出 |
| `data_volume/hermes/state` | `/var/lib/hermes-research` | 本地 SQLite 队列与进度 |

表中的 `data_volume` 均位于 `/home/machine/`。SQLite 位于 72 本地文件系统，不使用网络共享盘。容器以 UID/GID 1000 运行、移除 capabilities，不挂载 Docker socket。

Hermes 加入新 `hermes_runtime` 网络及现有 `cronjob_default`。调度器请求 `http://hermes:8090/internal/api/v1/research/runs`，内部 Bearer token 只保存在私密配置及 scheduler headers。异步回调走 `http://cronjob:8082`。宿主仅监听 `127.0.0.1:8090`，用于验收。

nginx 加入 `hermes_runtime`，仅代理 `/hermes-api/api/v1/research/` 下的 GET/HEAD 请求。`/hermes-api/` 其他路径返回 404，写请求返回 403。公开页面不包含内部 token。nginx 修改前保存原配置，校验后 reload；不重新创建 nginx、cronjob、Leto 或其他现有容器。

## 操作命令

以下命令在 142 仓库根目录执行，使用现有 venv。SSH 严格校验已登记 host key；部署密码优先取 `CHAOS_DEPLOY_PASSWORD`，也兼容现有部署配置中的生产凭据。任何密码、key、完整 config 或 env 内容都不能打印到日志或提交。

```bash
venv/bin/python deploy/scripts/deploy_hermes.py runtime --source-archive /home/machine/.cache/chaos/hermes/hermes-source-cf4f3a739681.tar.gz
venv/bin/python deploy/scripts/deploy_hermes.py status
venv/bin/python deploy/scripts/deploy_hermes.py provision --key-file /home/machine/.config/chaos/hermes-openrouter.env
venv/bin/python deploy/scripts/deploy_hermes.py app
venv/bin/python deploy/scripts/deploy_hermes.py deploy
venv/bin/python deploy/scripts/deploy_hermes.py nginx
```

`runtime` 和 `app` 返回后台构建 PID、镜像名及日志路径。必须等待对应构建成功，再执行下一步依赖操作。`deploy` 只使用已经存在的应用镜像，记录所有运行容器的身份，启动 Hermes 后验证 readiness 和无关容器身份；不创建或触发 cronjob。生产 MinIO 复用 Artemis 配置中的 `chaos-prod` bucket；仅新增 `agent_research` 对象前缀。Prompt seeding 与首期调度由研究应用的验收流程负责。

`provision` 首次从生产 Artemis 复制 MinIO 的必要字段并生成内部 token；已有应用配置予以保留。OpenRouter key 仅从 142 的 0600 私密文件读取后写入 72 的 0600 env 文件。新 key 生效需重新创建 Hermes；不得将 key 放入 Dockerfile、镜像、Git、URL 或 CLI 参数。

## 验收与恢复

验收覆盖固定模型真实 tool call、Hermes terminal/web_search、网页实际提取、应用 readiness、MinIO 对象读写、调度器异步完成及只读 nginx 代理。研究质量另由 JSON schema、来源引用、确定性计算和数据缺口检查判断。模型仅声称完成检索不算证据，应检查 Hermes 原生 session/log 与网页缓存。

每次应用发布记录 `/home/machine/docker_deploy/hermes/release-<UTC时间>/`，含原有容器身份、旧 compose（若存在）和通过的 readiness 记录。更新失败时保留镜像、状态库与研究数据；如有旧 compose，仅用它恢复 Hermes 服务。首次部署可停止 Hermes 并恢复 nginx 原配置，保留数据排查。不要删除现有 scheduler 定义、MinIO 历史或其他服务。

## 免费模型额度实测

2026-10-27 只读访问 `GET https://openrouter.ai/api/v1/key`，确认该 key 是 free tier：`data.free_model_daily_requests` 显示日额度 50，检查当时已用 7、剩余 43。此接口只读取并保留免费请求计数，不归档包含 label、余额等信息的完整返回。

[OpenRouter 官方限制文档](https://openrouter.ai/docs/api_reference/limits) 将该计数定义为 UTC 自然日，并说明免费模型请求限制。每次研究最多 60 轮，五项研究不能假定一天内全部完成。研究任务应保留深度，在额度耗尽时持久化等待，并在下一 UTC 日重新核查后从原 Hermes session 继续；不得改用其他模型或生成假结果。增加同一账号下的 key 不会自动提高全局额度。

## 部署层验收（北京时间 2026-10-28）

最终应用采用后端提交 `508f4f591179` 的 26 项测试版本，镜像 `hermes-research:v0.1.0-7613499f3887`；应用镜像 SHA256 `e73cce7a91acba80977cd07539dfab88429b4d21326800f670469d10fa8dbc0b`；runtime 镜像 SHA256 `4307602b937491ecb1a91e1946d9f7ca7e73eb33d74cab00b4fd484bbdde9e1a`。生产容器 `2515167af7cf`，发布快照为 `/home/machine/docker_deploy/hermes/release-20261027-164109`（目录时间使用 UTC）。

应用 `/health/ready` 返回 ready、版本 0.1.0、指定模型、`needs_attention:false`。从 cronjob 容器访问同一健康接口成功；nginx 公网路径 GET periods=200、POST periods=403、internal 路径=404，原有服务容器身份保留，Leto 未下线。后续每次重新创建 Hermes 都必须执行 nginx 模式校验并 reload，避免 nginx 缓存旧容器地址。

原生会话证据中，初次 CLI 联网测试有 7 次工具调用、5 次主会话 API 调用。网页提取实取统计局页面 13,164 字符。官方 gateway 控制验收不提交任何 prompt：无 owner 时明确返回无法确认，连接已完成的空闲会话后返回 `settled:true / interrupted:false / already_idle`。回执存放于 `research/_smoke/control-receipt.json`。应用在超时/停机时使用 Hermes 自己的 `/opt/hermes/.venv/bin/python` 运行官方 RPC 控制，确认 turn 已停止后才释放 viewer；关闭 CLI viewer 本身并不表示 gateway 的 agent 已停止。

主模型与该源码版本全部 19 个辅助任务均显式固定为 `openrouter / nvidia/nemotron-3.5-super-vl:free`，各任务 fallback_chain=[]，顶层 fallback_providers/fallback_model=[]，关闭 prefer_fast_model，并将备用 OpenRouter 路由也固定为同模型且 free_only=true。自动标题模型升级及后台 self-review 已停用，避免额外请求。此版本的 web_extract/session_search 已不使用辅助 LLM。原生配置解析验证回执为 `/home/machine/docker_deploy/hermes/model-policy-acceptance.json`，不含凭据。

首期触发、调度回调、实际研究结果的来源和质量仍由总体验收记录确认；以上 readiness 不代表研究报告已经完成。

首期已由总体验收流程触发：scheduler task 68 / run 41973，研究 run `4fde85a5acc14084a14b11e0d06a95d3`，周期 `2026-W43`。该记录仅确认首期已进入执行，不表示报告或回调已验收完成。执行中不重建 Hermes 容器或修改其配置。
