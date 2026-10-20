# 独立 Agent Runtime 服务设计（评审稿）

> 日期：2026-09-29　修订：2026-10-12　状态：开发环境已部署并接入　服务名：`leto`（Leto）

## 1. 目标与设计结论

建立一个独立服务，统一承接模型调用和可复用的 Agentic Harness，并对有限的模型、API key、并发和预算做集中管理。首批接入 Atlas 的 PDF 模型处理与 Artemis 的公司经营质量 AI 解读；Vector/RAG 只预留模型调用能力，不建设数据检索或索引平台。

**推荐边界：**调用方负责取得并准备输入、领域规则、prompt、字段/schema、文档解锁与解析、OCR、分段、业务结果校验、业务持久化和最终展示。`leto` 不连接 MinIO、PhoenixA 或其他业务数据源；它接收调用方已经准备好的 PDF、文本/页段或结构化上下文，只负责模型能力匹配、调用编排、资源调度、重试/回退、通用格式校验、运行记录及用量统计。

**推荐交付方式：**较长的 PDF/多页段模型任务默认 `async`，返回 run ID；Artemis 当前小型证据解读默认 `sync`，返回最终 JSON。SSE 仅传模型执行进度事件，首期不逐 token 输出未经调用方业务校验的结论。每个成功结果必须返回最终实际处理该结果的模型；发生 fallback 时同时返回完整模型尝试链，方便后续按模型评估质量。

## 2. 现状核对与迁移边界

| 现有实现 | 从代码确认的行为 | 迁入服务的部分 | 保留在调用方的部分 |
| --- | --- | --- | --- |
| Atlas 正式抽取 | `ExtractionOrchestrator` 从 MinIO 读 PDF、解锁、调用 `WholePDFExtractor`，以 `atlas-extraction-v2` 校验页码/版本/可读性后经 PhoenixA 保存 run/result | 模型调用/回退、key 与并发治理、通用 JSON/JSON Schema 格式校验、模型身份与用量记录 | MinIO 读取、解锁、解析/OCR/分段、语义与 prompt、字段/schema、证据及业务校验、PhoenixA 写入 |
| Atlas 发现抽取 | `FreeExtractionExtractor` 对文本 PDF 分段抽取再合并，记录覆盖截断与解析问题；Sampling 仅开发环境启用 | 按 Atlas 已准备的 PDF 或页段执行一次或多次模型调用，并按调用方提供的 merge prompt 执行模型合并 | 分段计划、覆盖判断、字段发现/审核、prompt 与 merge 规则、正式 profile 发布 |
| Atlas 当前 Harness | `KeyPool` 是进程内 key 并发控制；`FailoverLLMClient` 可按模型失败/校验失败切换，并带进程内熔断 | 跨调用方共享配额、分布式租约/速率限制、熔断、计量 | 业务校验逻辑的所有权 |
| Artemis 当前 AI Review | `company_quality.py` 先构造匿名结构化证据，`AIReviewService` 同步调用 OpenRouter，解析 JSON，必要时做一次仅修复格式的请求；HTTP 路由同步返回 | 模型连接、通用 JSON 格式修复/校验、密钥/预算/并发/审计、实际模型返回 | 经营证据构造、匿名化、业务 prompt/schema、禁止投资建议等领域校验、响应展示 |
| cronjob | 有自己的 PostgreSQL 数据源、schema 和迁移目录 | 借鉴服务自有持久化、迁移和运行生命周期 | 不让 cronjob 承担模型执行队列；定时触发仍可通过它调用新服务 |

代码依据：[`Atlas README`](../../app/projects/atlas/README.md)、[`Atlas 抽取编排`](../../app/projects/atlas/atlas/application/extraction_orchestrator.py)、[`Atlas 自由抽取`](../../app/projects/atlas/atlas/knowledge_production/extractor/free_extractor.py)、[`Atlas 模型配置`](../../app/projects/atlas/atlas/models/configs.py)、[`Atlas key 池`](../../app/projects/atlas/atlas/core/llm/key_pool.py)、[`Atlas failover`](../../app/projects/atlas/atlas/core/llm/harness.py)、[`Artemis AI Review`](../../app/projects/artemis/artemis/services/ai_review.py)、[`Artemis 证据包`](../../app/projects/artemis/artemis/services/bi/company_quality.py)、[`cronjob 配置`](../../app/projects/cronjob/config/config.yaml)。这里的“页面解读”当前实际输入是匿名的**结构化经营证据包**，不是网页 DOM 或截图；后者应作为以后单独定义的输入类型。

## 3. 范围与边界

### 首期实现

1. `model.generate`：接收调用方准备好的 PDF、文本、页段或结构化内容及 prompt，执行单次模型调用。
2. `model.generate.structured`：接收调用方提供的 JSON Schema，执行结构化输出与通用格式校验；Atlas 用它实现自由 JSON 或指定字段抽取，但 Atlas 自己负责 PDF 准备和业务校验。
3. `model.harness`：按照调用方提供的已分段输入和阶段 prompt 执行 map/merge、格式修复或多模型回退；服务不决定如何分段，也不定义抽取字段。
4. Artemis 以 `operation=artemis.evidence.interpret` 调用上述通用接口；这是追踪标签，不是 `leto` 内置的业务 workflow。prompt、输出 schema 和领域限制仍由 Artemis 提供和校验。
5. 多模型与 key 治理：能力匹配、优先级/失败切换、并发、RPM/TPM 和预算、使用与时延记录、管理接口。

### 后续扩展

- 可预留 embedding/rerank 等**模型执行接口**。`retrieval.search`、索引、切分、权限过滤、上下文组装和 grounded answer 的业务流程属于调用方；出现明确场景后由相应业务服务设计，`leto` 不持有向量业务数据。
- 本次前后端一并交付：管理功能集成在 Cthulhu `/leto`，提供运行、尝试链、模型/共享配额和用量视图，不再部署独立网页。当前单人使用模式不要求管理员登录凭证，管理 API 不展示或解密业务输入/结果正文。
- 通用开放式自主工具 Agent 暂不开放。首期 Harness 只使用服务内置的模型调用、格式校验、有限修复和 fallback；没有 PhoenixA、MinIO、任意网络或代码执行工具。

## 4. 总体架构

```mermaid
flowchart LR
    AS[MinIO / 业务数据] --> A[Atlas：取 PDF、解锁、OCR、分段、prompt/schema]
    BS[PhoenixA / 业务数据] --> B[Artemis：取数据、匿名化、prompt/schema]
    A -->|PDF bytes 或已准备文本/页段| API
    B -->|已准备结构化上下文| API
    C[cronjob：可选定时触发] -->|任务请求| API
    API[Agent Runtime API / 鉴权 / 幂等] --> AD[准入与预算]
    AD --> Q[持久化任务队列与公平调度]
    Q --> E[Harness 执行器 / 通用执行策略]
    E --> R[模型能力路由 / key 租约 / 熔断]
    R --> M[云端模型 / 本地模型]
    E --> V[通用 JSON / Schema 格式校验]
    V --> OUT[结果 + 实际模型 / SSE 进度]
    E --> DB[(leto DB：leto_dev / leto_prod)]
    R --> DB
    A -->|业务结果写入| P[PhoenixA API / 业务库]
    API -->|管理与用量查询| OPS[运维管理]
```

每个 run 对应一个通用执行策略，步骤限定为：`receive prepared input → select model → model call → structural validate → optional format repair/fallback → return`。如果 Atlas 已经提供多个页段和 merge prompt，Harness 可以按声明的顺序执行多次模型调用，但不负责决定页段边界、覆盖率或合并语义。

这里的 Agentic 是**受控的模型执行—结构验证—有限修复/换模型循环**。执行器只根据调用错误、限流、超时和通用格式校验结果决定重试或 fallback，不依据业务内容决定 OCR、补读、字段取舍或事实是否正确。后续增加工具调用时，工具也必须由调用方明确声明并由服务允许列表约束；不能获得业务数据库或对象存储的隐式访问权。

### Atlas PDF 模型调用流程

```mermaid
sequenceDiagram
    participant Atlas
    participant Store as MinIO
    participant Agent as leto
    participant Model as Model Provider
    participant Phoenix as PhoenixA
    Atlas->>Store: 获取 PDF
    Store-->>Atlas: PDF bytes
    Atlas->>Atlas: 解锁、质量判断、必要时 OCR/分段，构造 prompt/schema
    Atlas->>Agent: POST /v1/runs (PDF bytes 或已准备页段 + prompt/schema)
    Agent-->>Atlas: 202 run_id / QUEUED
    loop Atlas 声明的调用阶段 / 候选模型
        Agent->>Model: 调用（预算/并发租约）
        Model-->>Agent: 内容 + usage / 实际模型
        Agent->>Agent: 通用 JSON/Schema 校验；必要时格式修复或回退
    end
    Atlas->>Agent: GET /v1/runs/{id} 或 SSE 事件
    Agent-->>Atlas: 模型结果 + 最终实际模型 + 尝试链 + usage
    Atlas->>Atlas: 字段/证据/覆盖/可读性复核及 Claim 构建
    Atlas->>Phoenix: 保存抽取结果与业务知识
```

### Artemis 解读流程

```mermaid
sequenceDiagram
    participant UI as Cthulhu 页面
    participant Artemis
    participant Agent as leto
    participant Model as Model Provider
    UI->>Artemis: 请求公司经营质量 AI 解读
    Artemis->>Artemis: 读取数据并构造匿名证据包
    Artemis->>Artemis: 构造业务 prompt、JSON Schema 和限制条件
    Artemis->>Agent: POST /v1/runs (prepared input, sync)
    Agent->>Agent: 准入、模型能力匹配、输入大小与结构校验
    Agent->>Model: JSON 解读请求
    Model-->>Agent: 响应、usage、实际模型
    Agent->>Agent: 通用 JSON Schema 校验；必要时一次格式修复/fallback
    Agent-->>Artemis: 结构化 JSON + run_id + 最终实际模型 + 尝试链/用量
    Artemis->>Artemis: 禁止项、证据约束和其他业务校验
    Artemis->>UI: 现有业务 API 响应
```

## 5. 模块设计与职责

| 模块 | 主要职责与限制 |
| --- | --- |
| API/Auth | 服务间身份认证、作用域、请求/文件大小上限、幂等键、checksum、请求追踪；接收 PDF bytes、文本/页段或结构化上下文，不读取业务数据源 |
| Execution Policy Registry | 保存通用策略版本：单次/多阶段调用、允许能力、重试/fallback、格式修复、deadline 和预算；不保存 Atlas/Artemis 的业务 prompt、字段定义或领域校验器 |
| Input Relay | 将调用方已经准备好的 PDF 或内容适配到 provider 请求；只做传输级 MIME/大小/checksum 检查和异步任务的短期暂存，不解锁、不解析、不 OCR、不分段 |
| Harness Engine | 执行调用方声明的阶段，每阶段控制尝试次数、deadline、取消、失败恢复和停止条件；不产生业务步骤或自行补充上下文 |
| Model Registry & Router | provider adapter、能力/限制注册、任务适配、候选排序、固定模型与动态路由区分、真实 routed model 核验、熔断与回退 |
| Capacity Manager | 按环境、调用方、operation、provider、key、模型和本地 GPU 管控并发/队列/速率/预算；公平调度和租约回收 |
| Structural Validator | 检查 JSON 可解析性、调用方提供的 JSON Schema、响应大小和 provider envelope；不判断字段事实、证据页码、文档可读性、禁止项或领域正确性 |
| Usage Ledger | 每次模型尝试和每个 run 的时间、状态、token、费用估算/实值、key ID、原因码；不保存明文 key、原始完整证据和模型思维链 |
| Admin/Observability | 配置/限额操作、按维度查询、告警、保留期、审计与聚合指标；管理操作与模型执行分权 |

**业务规则的归属：**Atlas 的文档来源、解析/OCR/分段、ontology、prompt、字段/schema、Claim 验证和 PhoenixA 持久化全部仍属于 Atlas；Artemis 的证据准备、匿名化、prompt/schema、公司经营约束和页面 API 全部仍属于 Artemis。调用方可提交 `prompt_id/version/hash` 和 `schema_id/version/hash` 作为可追踪元数据，但 `leto` 不拥有或发布这些业务资产。上线迁移时先双跑比对，再把旧模型直连改为新服务调用。

## 6. 模型能力注册与选择

模型条目使用版本化配置，至少包含：`provider`、`endpoint_id`、`requested_model_id`、`actual_model_policy`（固定/可能被路由）、`credential_refs`、`modalities`（text/pdf/image）、`pdf_direct`、`json_schema_api`、`json_object_api`、`tool_calling`、`streaming`、`thinking`、上下文和最大输出 token、超时、每 token 价格/免费额度、可用环境、数据外发等级、RPM/TPM 与并发限制。能力值分为 `declared` 与 `verified_at`；上线或模型变更时用小型探针验证，探针失败则禁用相应能力。

路由先按**硬约束**筛掉不适合的模型（输入模态、Schema API、上下文、数据等级、环境、本地显存和剩余预算），再按 execution policy 排序（调用方提供的质量偏好、预计成本、预计时延、健康度）。请求中的 `preferred_model` 只是偏好；不能绕过硬约束。对 `openrouter/free` 这类动态路由必须记录请求模型和 provider 实际返回模型；如果实际模型不在允许集合，结果不能直接接受。对正式 Atlas 抽取，建议使用已验证的固定模型作为主路径，动态免费路由可用于开发发现或经过逐任务验收的 fallback。

配置范例（仅结构示意，秘密值存密钥管理系统）：

```yaml
execution_policy: structured-generate@v1
required_capabilities: [pdf_or_text_input, structured_json]
allowed_models: [fixed_text_model_v1, local_text_model_v1]
max_model_attempts: 3
max_total_input_tokens: 120000
max_output_tokens: 12000
deadline_seconds: 900
fallback_on: [rate_limited, timeout, invalid_json, schema_rejected]
require_actual_model_identity: true
```

`structured_json` 必须细分成“支持原生 JSON Schema”“只支持 JSON object”“只能提示词约束”三档；服务可按调用方提交的 schema 做通用结构校验，但不能把提示词约束当成模型能力保证。`pdf_direct` 与 `text_input` 分开配置：调用方传原始 PDF 时只路由到支持 PDF 的模型；要使用文本模型时，调用方先完成解锁、解析/OCR 和分段，再把文本或页段传入。

## 7. API 草案

所有 API 以 `/v1` 起始，服务间使用 mTLS 或短期 service token；`caller_id` 从认证身份得出，不信任请求体。当前单人使用模式下，管理 API 无需管理员登录凭证；服务间模型执行仍使用调用方凭证。OpenAPI 作为实施时的合同，下面定义必需语义。

| 接口 | 用途 | 返回 |
| --- | --- | --- |
| `POST /v1/runs` | 提交 execution policy、调用方准备的内容、prompt/schema、模型偏好、`delivery` 和 deadline；Header `Idempotency-Key` | `sync` 成功 `200` 最终结果；`async` 返回 `202`、`run_id`、状态 URL |
| `GET /v1/runs/{run_id}` | 状态、时间、通用格式校验、最终实际模型、尝试链、用量、结果或错误码；按调用方隔离 | `200` |
| `GET /v1/runs/{run_id}/events` | SSE 进度/阶段/结束事件，支持 `Last-Event-ID` 重连 | `text/event-stream` |
| `POST /v1/runs/{run_id}/cancel` | 取消排队任务或尽力取消执行中任务；已向 provider 发出的费用仍计入 | `202` 或终态 |
| `GET /v1/execution-policies`、`GET /v1/models` | 通用执行策略与模型能力摘要，不暴露 key | `200` |
| `GET /v1/admin/usage` | 按时间段/调用方/operation/provider/model/key_id 聚合请求、成功率、token、成本、排队和调用时延 | `200` |
| `GET /v1/admin/runs/{id}/attempts` | 每次尝试的路由、状态、错误类型、时间与用量 | `200` |
| `POST /v1/runs/{run_id}/quality-feedback`（预留） | 调用方回传自己的 `accepted/rejected`、评分和原因标签；服务只关联实际模型，不解释业务含义 | `202` |
| `PUT /v1/admin/limits/{scope}` | 调整限额/预算/启停，带版本号防并发覆盖并记录审计 | `200` |
| `POST /v1/admin/credentials` | 注册密钥引用及额度；仅接受 Secret Manager 引用，不返回明文 | `201` |
| `POST /v1/admin/execution-policies/{id}/versions` | 发布通用 Harness 策略版本；不得包含业务 prompt/字段规则 | `201` |

请求示例（定向 PDF 抽取）：

请求使用 `multipart/form-data`：`metadata` 是 JSON part，`document` 是 Atlas 已取得并准备好的 PDF 文件 part。

```json
{
  "execution_policy": {"id": "structured-generate", "version": "1"},
  "delivery": "async",
  "operation": {"name": "atlas.document.extract", "version": "atlas-extraction-v2"},
  "input": {"type": "pdf_upload", "file_part": "document", "sha256": "..."},
  "instructions": {
    "system_prompt": "由 Atlas 生成的完整 system prompt",
    "user_prompt": "由 Atlas 生成的抽取要求",
    "response_mode": "json_schema",
    "response_schema": {"type": "object", "properties": {}, "required": []},
    "prompt_id": "atlas-report-profile",
    "prompt_version": "2026-09-29",
    "prompt_hash": "..."
  },
  "model_preferences": {"preferred": ["fixed-pdf-model-v1"], "allow_fallback": true},
  "deadline_seconds": 900,
  "client_reference": "atlas-extraction-123"
}
```

字段列表、profile 和 JSON Schema 由 Atlas 生成并负责正确性。若 Atlas 已经完成文本提取或分段，`input.type` 可改成 `text` 或 `text_chunks` 并直接提交内容；分段顺序、页码元数据和可选 merge prompt 也由 Atlas 提供。服务拒绝对象存储引用、开放 URL、任意可执行代码和业务数据查询指令，不会根据 `document_id` 自行取数。

Artemis 同步调用示例（`evidence` 由 Artemis 匿名化后构造，外部页面 API 不直接调用本服务）：

```json
{
  "execution_policy": {"id": "structured-generate", "version": "1"},
  "delivery": "sync",
  "operation": {"name": "artemis.evidence.interpret", "version": "company-operations-v1"},
  "input": {
    "type": "structured_context",
    "content": {"score": {}, "annual_trend": [], "quarterly_trend": [], "warnings": []}
  },
  "instructions": {
    "system_prompt": "由 Artemis 提供的经营质量审查 prompt",
    "response_mode": "json_schema",
    "response_schema": {"type": "object", "properties": {}, "required": []},
    "prompt_id": "artemis-company-operations",
    "prompt_version": "1"
  },
  "deadline_seconds": 45,
  "client_reference": "artemis-review-request-123"
}
```

`overall_assessment`、`operating_strengths` 等字段由 Artemis 的 schema 定义，`leto` 只检查响应是否符合这个 schema。禁止投资建议、匿名性和事实依据等业务要求仍由 Artemis 校验。新服务返回实际模型、格式修复标记和 run ID，供问题追踪。

最终结果封套示意：

```json
{
  "run_id": "run-uuid",
  "status": "SUCCEEDED",
  "execution_policy": "structured-generate@1",
  "operation": "atlas.document.extract@atlas-extraction-v2",
  "result": {"fields": {}, "evidence": [], "missing_fields": []},
  "structural_validation": {"status": "PASSED", "schema_hash": "...", "format_repaired": false},
  "model_execution": {
    "provider": "openrouter",
    "requested_model": "fixed-pdf-model-v1",
    "selected_model": "provider/model-a",
    "actual_model": "provider/model-a-202609",
    "identity_source": "provider_response",
    "identity_verified": true,
    "fallback_used": true,
    "successful_attempt": 2
  },
  "attempts": [
    {"sequence": 1, "stage": "extract", "selected_model": "provider/model-b", "actual_model": "provider/model-b", "status": "FAILED", "error_code": "RATE_LIMITED"},
    {"sequence": 2, "stage": "extract", "selected_model": "provider/model-a", "actual_model": "provider/model-a-202609", "status": "SUCCEEDED"}
  ],
  "provenance": {"input_sha256": "...", "prompt_id": "atlas-report-profile", "prompt_version": "2026-09-29", "prompt_hash": "..."},
  "timing": {"queued_at": "...", "started_at": "...", "completed_at": "...", "queue_ms": 0, "provider_ms": 0, "total_ms": 0},
  "usage": {"input_tokens": 0, "output_tokens": 0, "token_source": "provider", "estimated_cost": null}
}
```

`actual_model` 是成功生成最终结果的实际模型，必须出现在成功响应中。优先取 provider 响应；固定模型 endpoint 未返回该字段时可用已锁定配置补充，并把 `identity_source` 标为 `fixed_endpoint_config`。动态路由 provider 若不返回实际模型且策略要求可识别模型，则本次结果失败为 `MODEL_IDENTITY_UNVERIFIED`，不能用请求模型冒充。`attempts` 返回所有模型尝试的阶段和脱敏摘要；多阶段任务可因此看出各页段和 merge 分别用了哪个模型，单阶段任务则直接由 `model_execution.actual_model` 定位。

当前先做好质量分析的数据关联，不要求马上建设评分系统。后续 Atlas/Artemis 可通过预留的 feedback API 回传自己的验收结果，服务按 `operation_version + prompt_hash + schema_hash + actual_model` 聚合成功率或评分；它不保存业务判定逻辑，也不能把不同 operation 的评分直接混为一个“模型总分”。

状态：`QUEUED → RUNNING → SUCCEEDED | PARTIAL | FAILED | CANCELLED | EXPIRED`。`PARTIAL` 只表示调用方声明的多阶段执行有部分阶段完成，不表示 PDF 覆盖或业务字段完整；单次调用只返回成功或失败。JSON Schema 通过只表示结构合法，业务是否可接受由调用方决定。`429` 为调用方速率/预算/队列限制，`503` 为无可用模型能力，`502` 为 provider、格式或模型身份问题，`504` 为 deadline；错误结构带 `code`、`run_id`、`retryable`、`retry_after_seconds`，不泄露 provider 响应原文。

### 流式与一次性返回的取舍

| 场景 | 首期方式 | 原因 |
| --- | --- | --- |
| Atlas PDF/多页段模型任务 | `async` + 查询最终结果；可用 SSE 看模型阶段进度 | 大输入、多次模型调用和 fallback 可能耗时较长；Atlas 在拿到最终结果后再做业务验证 |
| Artemis 当前 AI Review | `sync` 最终 JSON，短 deadline；队列过长时快速报忙并让现有页面显示可重试状态 | 输入为小型结构化证据，现有页面期望单次 JSON；避免展示未经校验的片段 |
| 未来开放式问答 | 经评估后可 `stream` 文本 token，同时发送引用/校验结束事件 | 只有接受渐进式内容的 UI 才使用；最终结论与证据仍需完成校验 |

SSE 事件只含 `run.accepted`、`stage.started`、`stage.completed`、`stage.warning`、`run.completed/failed` 等结构化元数据。事件编号单调递增并保留短期重放；断线后以 `Last-Event-ID` 继续。若 `sync` 请求超过调用方 deadline，可转换为 `202` 仅在调用方明确设置 `allow_async_fallback=true` 时进行，避免现有 Artemis API 合同意外变化。

## 8. 资源、密钥与成本治理

**两类 key 分开：**调用方的 service credential 用于认证与权限；上游 provider API key 仅在 `leto` 保存引用并使用。每把 provider key 有 `key_id`、provider、可用模型、环境、启停、并发、RPM/TPM、日/月预算和轮换时间；运维接口只显示末尾掩码及 ID。优先使用 Secret Manager/环境注入并支持轮换；不能把明文 key 放进 Git、数据库业务字段、日志或错误响应。本地无鉴权模型仍有虚拟 key slot 用于并发配额。

**准入顺序：**鉴权/权限 → execution policy、输入大小与环境 → 调用方限额 → 预算预留 → 公平队列 → 模型能力/健康度 → provider/model/key/本地 GPU 租约。Atlas 批量模型任务与 Artemis 交互调用分队列优先级，并为交互调用保留可借用的少量容量；每个调用方设置并发上限，防止一个批任务占满免费 key。排队有最大长度与等待时间，超出返回明确的 `retry_after_seconds`。

**跨实例正确性：**进程内 `asyncio.Semaphore` 只能限制单实例。首期用 PostgreSQL 持久队列和带 TTL/heartbeat 的执行租约、key 租约，以及事务性的窗口计数/预算预留；worker 通过 `FOR UPDATE SKIP LOCKED` 领取任务。provider 调用期间不持有长数据库事务。租约过期回收须带 fencing token，避免旧 worker 继续提交结果；幂等键及结果版本阻止重复完成。若实际流量证明 PostgreSQL 计数成为瓶颈，再引入 Redis 做短期令牌桶，PostgreSQL 仍保存最终审计。

**用量与费用：**每次尝试分别记录请求/真实模型、key_id、开始/结束时刻、排队/连接/首字节/生成/校验耗时、输入/输出 token、provider usage 原值、价格版本、估算成本与状态。多次重试/格式修复/回退都计费并累计到 run；不能只记最后成功的一次。provider 没有 usage 时用本地估算并标 `token_source=estimated`；费用未知则 `null`，不可报成零。预留预算按最坏可接受 token 估算，完成后结算；超时但 provider 可能已处理的请求标 `usage_unknown`，后续对账。免费额度也有本地限额，不假设永远可用。

**故障策略：**429 尊重 `Retry-After` 并冷却相应 key/model；5xx/网络超时有限退避；JSON/schema 无效可按 policy 做一次“只修格式”的受控模型调用，不能借此补充业务事实。字段、证据、可读性或其他业务错误由调用方判断并决定是否重新提交。每阶段与全 run 有重试和 token 上限；超过预算或 deadline 立即停止。Circuit Breaker 以模型/endpoint 范围记录，短期故障可切换，经探测恢复。

## 9. 数据存储与环境隔离

建议复用现有 PostgreSQL **部署能力/实例**，为新服务建立一个独立数据库 `leto`，在其中设 `leto_dev` 和 `leto_prod` 两个 schema。这里的“一个 DB”指一个 PostgreSQL database；不把活动记录塞入 PhoenixA 的 `ods/dwd` 等业务 schema，也不由 PhoenixA 的迁移管理。借鉴 cronjob 自有迁移目录，新服务维护一套迁移文件，分别对两个 schema 执行并保存各自的迁移版本记录；生产迁移和业务服务切换单独执行；本次仅上线 142 开发服务。实际实施前核对现有 PostgreSQL 权限/备份和容量；共享实例仍有资源竞争与共同故障域。

| 表（每 schema 一套） | 核心字段 |
| --- | --- |
| `execution_policy_versions` | 通用 policy/version、能力要求、重试/fallback、格式修复和预算规则；不保存业务模板 |
| `model_endpoints`、`model_capabilities` | provider、实际模型策略、能力声明/验证时间、上下文/超时、环境可用性 |
| `credential_refs`、`limit_policies` | secret 引用、key_id、环境/作用域、并发、速率和预算；无明文密钥 |
| `runs` | caller、operation/version、policy/version、幂等键 hash、输入/prompt/schema hash、状态、排队/开始/结束时间、最终实际模型、错误码、结果引用 |
| `run_steps`、`model_attempts` | 阶段状态、请求/选择/实际模型、模型身份来源、key_id、耗时、token/成本、通用格式校验/错误码；一 run 多 attempt |
| `quality_feedback`（预留） | run/attempt、调用方、operation/version、实际模型、accepted/score、原因标签和评价时间；不存业务规则 |
| `leases`、`rate_windows`、`budget_ledger` | 跨实例并发、速率和预算预留/结算；租约过期与 fencing token |
| `run_events`、`admin_audit` | 可重放阶段事件、配置/额度修改审计 |

正文 PDF 仍由 Atlas 在原 MinIO bucket 管理，`leto` 没有 MinIO 凭证，也不保存源对象引用作为取数入口。同步请求只在调用期间持有内容；异步请求为跨进程/重启恢复可进入服务自有的加密临时 payload store，按短 TTL 删除，它只是模型调用的技术暂存，不承担文档来源和业务生命周期。运行库默认只保留输入/prompt/schema hash、大小与类型、脱敏元数据、模型结果或加密结果引用、通用格式错误和运营指标。原始 prompt/输入/响应需要调试时走显式授权的短期采样。建议 run/attempt 明细保留 90 天、聚合用量 1 年、事件 7 天，临时 payload 在终态后尽快删除；这些均为待评审默认值。

`leto_dev`、`leto_prod` 用**不同数据库角色、不同 provider secret、不同连接池和迁移身份**；各角色只被授予自己的 schema 权限，生产服务不得用 dev 角色。备份/恢复按 schema 演练，恢复时避免覆盖另一个环境；强隔离要求提高或成本可接受时可再拆为两个 database/实例。模型调用产生的生产数据和使用记录不得流入 dev schema。

## 10. 安全、质量与可观测性

- 输入只做传输级 MIME、大小、checksum、token 估算和 provider 限制检查；密码、损坏、OCR、页数/覆盖质量由 Atlas 在提交前处理。文档内容仍视为不可信数据，不能改变服务工具权限或获得外部数据访问。
- Artemis 匿名化和敏感字段判断在调用前完成；服务可执行统一的 payload 日志脱敏，但不承担领域匿名化正确性。第三方 provider 的数据外发策略按调用方、operation 和环境配置；本地模型亦需记录实际版本。
- 页码、证据、字段、可读性、覆盖率和缺失项均是调用方的业务输出与校验责任。`leto` 返回的 `structural_validation=PASSED` 不代表内容真实、完整或业务可用。
- 模型准入需要两层评价：服务自身验证协议/格式/模型身份/稳定性；Atlas、Artemis 分别用自己的业务评价集验证质量。业务评价结果可回传为按 `actual_model + operation_version` 聚合的质量标签，但原始样例和判定规则留在调用方。
- 指标：提交率、排队深度/等待、运行成功率、按阶段失败率、provider/key 429、熔断、模型身份缺失率、fallback 率、token 与成本、P50/P95/P99 总时延及 provider 时延。按环境/调用方/operation/selected_model/actual_model 分组；日志以 `trace_id/run_id/attempt_id` 关联。
- 告警：交互任务排队过久、可用模型为零、预算接近上限、key 429 激增、结果校验失败率升高、数据库租约回收异常。管理操作留操作者、旧值/新值 hash、时间和审批引用。

## 11. 分阶段接入与验收

1. **合同与基线：**冻结“调用方准备输入 → Runtime 调用模型 → 返回模型结果/身份”的接口合同，以及 Atlas、Artemis 当前时延/成功率/用量基线。确定首批模型、能力探针和实际模型身份规则。
2. **最小服务：**部署独立 DB/schema、认证、model registry、统一调用/计量、全局 key 配额与结构化同步 API。Artemis 先以开关切入，保持外部页面 API 和 Artemis 业务校验不变；双跑对比响应、模型身份和用量。
3. **PDF 模型调用：**实现 PDF multipart、文本/页段输入、异步 run 与 SSE 进度。Atlas 保留 MinIO、解锁、OCR、分段、prompt/schema 和业务校验；先接开发 Sampling，再接正式抽取。新旧路径对同一准备后输入比较最终实际模型、输出、失败/重试、时延和成本。
4. **集中治理：**增加跨实例公平队列、预算、管理/审计 API、告警、容量压测及故障注入；所有现有直连模型代码在迁移验证后逐步下线。
5. **RAG 评审门：**只有确定业务问答/检索任务、数据权限和评价集后，由业务服务设计向量化、索引更新和检索；新服务届时只补所需 embedding/rerank/generation 模型调用能力。

验收最低条件：服务没有 MinIO/PhoenixA 等业务数据源凭证；同一幂等请求复用同一逻辑 run、checksum 冲突被拒绝且不重复提交结果；worker 在 provider 调用期间丢失时标记用量未知，不宣称上游计费 exactly-once；多实例并发不超过 key 与全局限制；超时/取消/worker 崩溃后租约可恢复且不会双写；每个成功结果都返回最终实际模型和身份来源，每次尝试可查模型、token 来源和耗时；Atlas/Artemis 继续完成各自业务校验；dev/prod schema 和密钥权限互不串通。

## 12. 评审时需要定下的选择

1. **服务命名与运维归属：**暂用 `leto`；通用 execution policy 由该服务维护，Atlas/Artemis 各自维护业务 prompt/schema 及版本。
2. **首批模型策略：**Atlas 正式抽取使用哪些固定/本地模型作为主路径，免费动态路由是否只用于开发或经任务级验证后允许回退。
3. **共享 DB 落点：**确认现有 PostgreSQL 实例是否容纳独立 `leto` database、`leto_dev/leto_prod` schema，以及备份/权限安排。
4. **保留期与调试数据：**run 明细 90 天、聚合 1 年、事件 7 天只是建议值；确认是否允许受控保存原始 prompt/响应及其审批方式。
5. **异步输入暂存：**确定 PDF/页段 payload 的加密临时存储、终态删除时限和故障恢复需求；若不允许暂存，则 PDF 任务只能同步或由 Atlas 负责重新提交。
6. **交互体验：**Artemis 当前同步 JSON 期限建议按实测 P95 设置；超时后页面是明确报忙、允许用户重试，还是增加异步 run 查询。


## 13. 2026-10-12 代码评审与实施决议

**结论：边界合理，可实施；本次补实迁移兼容性、异步故障语义和可执行部署。** 服务命名为 **Leto**，目录 `app/projects/leto`；名字已按用户意见避开 Hermes。数据库落在 35 的独立 `leto` 库，以 `leto_dev` / `leto_prod` schema 区分环境，每个环境分离应用与迁移角色。142 的运行服务仅使用 dev 应用角色。

### 必须修正的假设

1. **不能承诺上游 exactly-once 计费。** PostgreSQL 幂等、租约和 fencing 可以防止同一逻辑任务重复领取/写结果，但无法撤销 provider 已接受的请求。worker 崩溃时终止为用量未知并保留租约，不自动重放；客户端可用同一幂等键查询既有 run。
2. **迁移覆盖 Atlas 所有模型角色。** 除 PDF/发现抽取，还包括 Query、company review、实体候选 rerank/cluster 和 crosswalk。统一 runtime 构造入口替换 provider 客户端；不开旁路自动直连。
3. **业务拒绝后的 fallback 留在调用方。** 当前 Atlas Harness 接受 Python 业务 validator，不能把 validator 远程执行或交给 Leto；Atlas 继续决定业务结果是否接受和是否换模型。Leto 接管每一次模型请求的资源配额、结构校验和计量。Atlas 本地 Pydantic validator 的有限重试保留。
4. **共享配额按实际 credential/GPU 标识合并。** 同一 key 不能因模型别名不同被当作不同池；Ollama 同一 endpoint 的 extraction/agent 共享 GPU slot。限额采用跨进程事务预留，未知 usage 保留 reservation。
5. **首版拒绝远程 JSON Schema 引用与客户端 endpoint。** 避免 Schema 校验触发网络读取；所有 provider endpoint 只来自服务配置，provider 请求不跟随重定向。PDF 仅作传输校验和转发。
6. **幂等输入包含请求参数和 PDF checksum。** 同一 caller + key 的参数变化返回 409。服务凭证、operation/model 允许范围和读取/取消权限分别检查。
7. **取消和超时不抹掉已发生用量。** 保留每次失败、修复、回退的 attempts，provider 未给用量时标记估算/未知，费用 null。请求取消后不启动新阶段，执行中调用的 lease 不提前释放。

### 首版实际合同与运维

以 Leto `/docs` 的 OpenAPI 和 `app/projects/leto/README.md` 为实际合同；第 7 节是完整目标草案。首版实现 `POST/GET/cancel/events /v1/runs`、text/context/PDF multipart/chunks-map-merge、全 run 尝试上限和 deadline、运行持久化与加密暂存、共享 key/GPU 并发、RPM/TPM/日 Token 预算、交互容量保留、结构校验/有限修复、实际模型身份、元数据管理页和 admin audit。

管理查询实现为 `/admin/api/models`、`/admin/api/runs`、`/admin/api/runs/{id}`、`/admin/api/summary`；配置在私密文件中版本化，首版不开放在线注册 key 或变更额度。未来再加入完整 execution-policy registry、质量反馈、费用价格对账、一年聚合归档与 embedding/rerank。首版多阶段 run 要求全部阶段成功才交付最终结果；阶段失败终态为 FAILED，已有尝试仍可追踪，不把模型部分完成解释为业务部分成功。

部署端口为 142:8088，独立 venv 与 user systemd `leto.service`；新服务没有 Docker 依赖，同时提供 Dockerfile/Compose 给支持 Docker 的环境。`deploy/scripts/deploy_leto.py` 创建不可变 release、先测试后切换、检查 readiness、失败恢复上一 release；迁移用独立身份预先执行。调用方切换需先验证临时实例，备份 config，确认运行中任务已排空，再只重启目标进程；回滚恢复旧 config 与启动环境，不能覆盖其他业务改动。

开发数据库建库、账户和 schema 已完成。网络白名单仅应允许 142 的两个 dev 身份访问 Leto 库；修改 pg_hba 必须备份原文件、验证规则并 reload，不能重启共享 PostgreSQL。生产 schema/角色预建不等于生产服务已部署或迁移已激活。


## 14. 开发环境交付状态（2026-10-12）

Leto 已部署到 142:8088，Cthulhu development-home 增加 /leto 入口；Atlas、Artemis runtime 开关已启用，原业务 API 保留。35 仅向 142 的 leto_dev / leto_dev_migrator 开放 SSL，实测 TLSv1.3；未切换 72 生产服务。

最终验证：Leto 23 项、Atlas 75 项、Artemis 39 项；前端构建通过；真实结构化/PDF/匿名解读、切换后的查询 API、worker 进程崩溃恢复及隔离 A-B-A 回滚通过。Atlas 业务 run 与 Leto client_reference 关联，业务记录 model_id 使用最终实际模型。连接失败未发送的消耗为零，已发送的未知用量保留预留。

现有 Ollama 170 endpoint 不可达，开发配置保留它为首选并提供 openrouter-free 回退；最终实际模型及尝试链可查。管理页面浏览器视觉验收受管理员策略阻止，构建和 HTTP/API 验证已完成。完整部署、秘密文件位置、回滚及验收证据见 `docs/installation/2026-10-12_LETO_DEVELOPMENT_DEPLOYMENT.md`。

## 15. 2026-10-20 production release

Leto0.1.1 and Atlas1.1.0 are installed on72; Artemis0.71.0 and Cthulhu0.52.0
use the independent runtime. Production uses `leto_prod` with SSL from72 and
separate application/migrator roles. Development remains in `leto_dev` on142.
Leto has no published host port; nginx serves `/leto-runtime/` and Atlas uses
18400. Production sampling is disabled and no new scheduled jobs were enabled.

The release passed full service/frontend regressions, actual caller model
execution, schema-role isolation and preservation checks for existing APIs,
tasks and unchanged services. Deployment, resume, rollback and original build
revision evidence are recorded in
`docs/installation/2026-10-20_LETO_PRODUCTION_RELEASE.md`.

## 16. 2026-10-21 Provider pools and Cthulhu sidebar

Leto0.2.0 adds a private file-backed provider catalog. Provider pools own multiple
credential slots and model aliases; models share slots by default or select a
subset. Existing caller aliases/permissions and endpoint options are preserved.
Credential IDs remain the usage/concurrency identity. Rejected/rate-limited keys
cool down independently; exhausted key budgets do not block a usable pool key.

Keys/configuration are not stored in PostgreSQL. The private YAML catalog uses
0700 directory/0600 files, atomic writes, a prior-file backup and revision checks.
Only idle runtimes activate edits; admission and activation share a lock.
Existing environment references remain server-side and newly entered keys never
appear in API responses. Leto still has no independent UI or admin login.
Cthulhu0.54.0 provides runs, provider/key management, model capacity and usage
through the existing route-derived sidebar. Deploy changes stay with Leto.
