# 当前模块地图

本文档告诉维护者和 coding agents 一项变更应放在哪里。它描述 `main` 上的代码，而不是推测性的 package 拆分。先阅读 [architecture.md](./architecture.md) 了解系统和所有权边界，再在移动或新增 backend code 前使用本文档。

## 变更路由

编辑前先选择最窄的所有者：

```mermaid
flowchart TD
    Change[What does the change own?]
    ProductRule{Product state or rule?}
    UseCase{Product use case or port?}
    AgentRuntime{Prompt, tool schema, North bridge, or result projection?}
    Persistence{SQL, ORM, lock, mapping, or UoW?}
    Provider{External provider protocol?}
    Transport{HTTP, SSE, queue, or cron entry point?}
    Wiring{Concrete dependency construction?}
    Browser{Browser presentation or interaction?}

    Change --> ProductRule
    ProductRule -->|yes| Domain[app.domain]
    ProductRule -->|no| UseCase
    UseCase -->|yes| App[app.services / app contracts]
    UseCase -->|no| AgentRuntime
    AgentRuntime -->|yes| Agent[app.agent]
    AgentRuntime -->|no| Persistence
    Persistence -->|yes| DB[app.repositories / db infrastructure]
    Persistence -->|no| Provider
    Provider -->|yes| Integrations[app.integrations]
    Provider -->|no| Transport
    Transport -->|HTTP / SSE| API[app.api]
    Transport -->|queue / cron| Workers[app.workers]
    Transport -->|no| Wiring
    Wiring -->|yes| Composition[app.dependencies]
    Wiring -->|no| Browser
    Browser -->|yes| Web[frontend/src/features]
    Browser -->|no| Reconsider[Recheck the ownership question]
```

| 变更 | 主要位置 | 排除在外 |
| --- | --- | --- |
| Calendar、task、reminder 或 voice state rule | `app.domain` | API、ORM rows、North |
| Product use case 或 deterministic orchestration | `app.services` | FastAPI routes、repositories |
| use case 所需的 provider、执行和事务接口 | `app.contracts` | API schemas |
| Conversation、Run、Interaction、封装生命周期 | `app.domain`、`app.services` | 调度领域、North |
| Prompt、模型可见 schema、工具绑定、运行时投影 | `app.agent` | 应用服务、领域实体 |
| Serialized scheduling tool operation | `SchedulingToolService`、`CalendarService` 和 `TaskService` | North、API routes |
| SQL 查询、锁、row mapping | `app.repositories` | services、domain |
| ORM 模型 | `app.models` | services、domain |
| 数据库 Session、事务适配器 | `app.db` | services、domain |
| HTTP 请求、响应和公开展示结构 | `app.schemas` | ORM models、repositories |
| 配置和公共认证原语 | `app.core` | 业务逻辑、HTTP routes |
| Services 和 adapters 的具体构造 | `app.dependencies` 按功能组织，HTTP 与 Worker 复用对应的构造函数 | 应用服务和领域模型 |
| HTTP、auth、request validation、SSE framing | `app.api` | 长时间运行的 Agent execution |
| Queue 或 cron entry point | `app.workers` | business rules、provider clients |
| ASR、email 或其他 external provider adapter | `app.integrations` | product policy |
| Browser presentation 和 interaction | `frontend/src/features` | trusted policy、persistence |

应用模块可以导入具体 Repository 类型，由 composition 构造并注入。领域模块只依赖领域类型和标准库。

## 依赖规则

箭头从 importer 指向 imported code：

```text
api / workers / serialized tool boundaries
  -> dependencies
  -> services + repositories + contracts + agent + db + integrations

agent Run driver
  -> North + Dayboard services + app/domain contracts

services
  -> repositories + schemas + contracts + domain

repositories
  -> models + contracts + domain records

db / integrations
  -> models or contracts where required

domain
  -> standard library and framework-free value types
```

## Package 契约

### Dayboard 领域

- **用途：** 确定性的 身份、Conversation、Run、Interaction、Calendar、Task、Reminder 和 Voice state 与 validation。
- **负责：** product entities、timing shapes、statuses、value objects 和 state rules。
- **公共契约：** application ports 和 adapters 消费的 domain records。
- **允许的依赖：** standard library 和 framework-free validation。
- **禁止的依赖：** app orchestration、API、composition、db、workers、tools、North、FastAPI 和 SQLAlchemy。
- **事务所有者：** 无；domain code 不 commit。
- **不变量：** product meaning 保持显式，不会变成通用 JSON `Item`。

### Dayboard 服务和应用契约

- **用途：** `services/` 执行产品用例与业务流程，`app/` 保存共享应用契约和展示模型。
- **负责：** Conversation、Run、幂等提交、Scheduling、Reminder、Voice、Account Recovery、clarification、query、recovery 以及面向 command 的 product policy。
- **公共契约：** application services，以及 外部提供商、运行时和事务接口。
- **允许的依赖：** Dayboard Domain、同层的应用接口和具体 Repository。
- **禁止的依赖：** API、composition、integrations、workers、North、FastAPI、SQLAlchemy、ORM models 和数据库 Session。
- **事务所有者：** 普通 HTTP 写入由请求级依赖提交。Run 与 Account Recovery 的 Service 明确控制跨步事务的时机。Worker、工具和独立结算适配器按照各自调用边界提交。
- **不变量：** ORM rows 和 provider-specific response objects 不会跨越 application ports。

### Dayboard Agent

- **用途：** Dayboard prompt、model-visible tools、dynamic binding、North assembly、stream projection、compact receipts、presentation artifacts 和 Run execution bridge。
- **负责：** scheduling language policy，以及 North runtime output 到应用层 execution outcomes 的转换。
- **预算：** `agent/budget.py` 从模型回调提取请求和用量。`services/provider_budget_service.py` 负责用户和模型维度的配额，以及同一 Run 内主模型与摘要模型共享的预算预留和结算。
- **结果：** `agent/run_result_projection.py` 解析 North 输出并核对候选绑定。`clarification_service.py` 生成澄清选项，`run_service.py` 将失败原因转换成用户提示。
- **公共契约：** Agent factory、`DayboardRunExecutionDriver`、result projectors、tool schemas。
- **允许的依赖：** North、Dayboard 业务契约和 Service。由依赖模块组装工具，并注入进度事件写入函数。
- **禁止的依赖：** Agent 模块不能直接导入 API、数据库、Repository 或依赖组装模块。Run 驱动也不能导入配置模块。
- **事务所有者：** SchedulingToolService 负责工具写入事务。RunExecutionCoordinator 负责流式结果卡片和摘要写入，并在终态投影前恢复回执。进度事件通过独立会话提交后才推送。
- **不变量：** model-visible receipts 包含 local product time；complete UTC entities 保留在 UI artifacts 中，永远不会进入同一 model context。

### 数据库适配器

- **用途：** `repositories/` 负责 SQL、数据读取与写入、行锁和 row mapping。
- **基础设施：** `models/` 存放 ORM 模型，`db/` 负责会话和事务适配器。
- **负责：** ORM rows，以及 rows 与 framework-neutral records 之间的转换。
- **公共契约：** 供 Service 调用的 Repository，以及事务和结算接口的数据库实现。
- **允许的依赖：** domain/core records 和 declared ports。
- **禁止的依赖：** natural-language policy、prompt decisions、HTTP presentation。
- **事务所有者：** 认证和语音 repository 管理各自明确的原子持久化操作。Run 的 Unit of Work 为应用层提供共享事务。
- **不变量：** contract 要求时，每个 product query 都按 user scope 限定。

### 组合根

- **用途：** 从 settings 和 concrete adapters 构造完整的 API 与 Worker scopes。
- **负责：** 仅 dependency wiring。
- **公共契约：** `dependencies/` 下各功能模块声明 Router 所需的请求级 Service 依赖，`dependencies/session.py` 管理 HTTP 会话依赖。命令提交、澄清与执行在同一次请求中复用会话和 Run 服务。
- **允许的依赖：** 构造所需的所有 concrete outer implementations。
- **禁止的依赖：** product decisions 或重复 workflows。
- **事务所有者：** 普通 HTTP 写操作在写依赖退出时提交，异常时回滚。需要在用例过程中提交的流程由 Service 或 Repository 控制。
- **不变量：** 不使用 service locator 或可变的 global request context。

### API 与 Worker

- **代码入口：** `api/router.py` 汇总所有路由；`health`、`reminders`、`calendar`、`tasks`、`conversations`、`commands`、`runs` 和 `voice` 模块分别拥有对应 HTTP 契约。进程级资源依赖位于 `dependencies/resources.py`，用户上下文依赖位于 `dependencies/auth.py`。命令入队由 `CommandService` 编排。
- **用途：** API 负责 HTTP/auth/SSE boundaries；Worker 负责 queued 和 cron entry points。
- **负责：** Router 拥有参数校验、可信上下文注入、HTTP 响应和 SSE 编码。Worker 拥有任务恢复与任务级资源。
- **允许的依赖：** application services 和 composition scopes。
- **禁止的依赖：** Router 不导入 SQLAlchemy、`app.models`、`app.repositories` 或 `app.db`。业务规则由 Service 执行，模型执行由 Worker 启动。
- **不变量：** queue payloads 只携带 `run_id`；Worker 从 PostgreSQL 恢复 identity 和 input。

### 集成

- **用途：** concrete ASR、email 和未来的 external-provider adapters。
- **负责：** provider protocol translation、authentication、timeout 和 provider-safe failures。
- **允许的依赖：** application provider ports 和 provider SDKs。
- **禁止的依赖：** domain policy 和 database transaction ownership。
- **不变量：** 外部 network call 期间不会保持 database transaction 打开。

### Web

- **代码入口：** `features/chat/runStreamState.ts` 负责 Run 事件归约、卡片合并和终态映射，`useRunStream.ts` 负责连接及恢复；`features/voice/recordingFormats.ts` 负责音频格式，录音资源的生命周期仍由 `useVoiceRecorder.ts` 拥有。
- **用途：** authenticated mobile presentation、REST/SSE transport、gestures、recording 和 server-state caching。
- **负责：** generated OpenAPI consumption、validated Run reducer、TanStack Query caches 和 UI-only state。
- **禁止的依赖：** intent classification、user identity authority、direct persistence，或将 assistant prose 解析为 schedule objects。
- **不变量：** live 和 refreshed schedule results 使用同一个 versioned presentation contract。

## 能力与事务地图

| 能力 | 持久化权威 | 原子边界 | 关键不变量 |
| --- | --- | --- | --- |
| Command submission | PostgreSQL 中的应用层 Thread/Run/event rows | idempotency claim + Thread resolution + queued Run + `message.human` + `run.created` events | 相同 retry 会解析到已有 Run |
| Run transition | 应用层 Run 和 durable event | compare-and-transition + corresponding event | model execution 在 transaction 外执行 |
| Run completion | 应用层 Run、assistant message、presentation、可选 Interaction | terminal state + message + presentation/Interaction | PostgreSQL 在 terminal product event/end sentinel 前提交 |
| Clarification continuation | 应用层 Conversation state 和 Run | idempotency claim + expected-version consume + new Run/message/event | old Run 保持 terminal；一个 answer 获胜 CAS |
| Schedule mutation | Calendar/Task 和 Reminder delivery rows；Agent 写入另保存 Run receipt | row-version write + Reminder cancellation/replacement；Agent 边界在同一事务保存版本化成功回执及 assistant 卡片 | product write 和 reminder state 不会分叉；Run 锁串行化写入、幂等回执重放和取消 |
| Reminder delivery | Reminder delivery 加 source projection | source lock + due claim + delivered/expired/cancelled transition | 先锁 source；queue states 不是 inbox states |
| Voice transcription | Voice transcript row | commit `processing`；external ASR；独立的 terminal commit | 绝不跨 ASR 持有 transaction |
| Provider usage | 以 user ID 和 Run 为 key 的 immutable aggregate | 独立的 user-scoped settlement transaction | accounting failure 不会替换 terminal Run outcome |
| Password reset | credential、reset tokens、sessions | password update + token consumption + session revocation | raw reset token 从不存储 |

## Event 与 payload 所有权

| 契约 | 封装/生命周期所有者 | 载荷含义所有者 | 消费者 |
| --- | --- | --- | --- |
| `PresentationEnvelope` | Dayboard domain/app | Dayboard | conversation history 和 Web |
| `EventExtensionEnvelope` | Dayboard domain/app | producing Dayboard/North adapter | 仅 durable diagnostics |
| `PendingInteraction` | Dayboard domain/app | Dayboard clarification schema | continuation API 和 Web |
| `ToolMessage.content` | North 传输 | Dayboard 紧凑回执 | 模型上下文 |
| `ToolMessage.artifact` | North transport | Dayboard presentation part | live projection 和 persistence |
| Browser `RunEvent` | Dayboard API/Web boundary | Dayboard safe projector | 一个 Web reducer |

不要用未版本化的 `dict[str, Any]` public protocol 替换其中任何一项。不要让 RuntimeJournal extensions 成为 browser message protocol，也不要通过查询当前 schedule rows 来重建历史 cards。

日程接口由 `api/calendar.py` → `CalendarService` → `CalendarEntryRepository` 处理，任务接口由 `api/tasks.py` → `TaskService` → `TaskItemRepository` 处理。

REST 调度查询与 Agent 工件共用 `schemas/calendar.py` 和 `schemas/tasks.py` 中的视图。分页结构和写入版本校验字段保留在 `schemas/scheduling.py`。模型可见的本地时间简短回执仍由 Agent 工具单独构造，不使用完整展示对象代替。

## 文档维护

只有在 module ownership、allowed dependencies、public cross-module contract 或 transaction boundary 发生变化时，才更新本文档。系统/进程/数据权威发生变化时更新 [architecture.md](./architecture.md)，ordering 或 recovery 发生变化时更新 [run-lifecycle.md](./run-lifecycle.md)。高成本决策的原因记录在 `docs/adr/`；不要在其他目录重复 ADR。

不要为每个 Python file 创建一份 design document。只有当稳定的 public contract 和多个不明显的不变量无法在此处保持清晰时，才新增专门的 module document；将其链接到本地图，并移除重复的 prose。
