# Dayboard 数据库设计

Dayboard 通过 [SQLAlchemy 模型](../../backend/app/models/) 和 [Alembic 迁移](../../backend/alembic/versions/) 管理 10 张 PostgreSQL 业务表。这个数字不含迁移版本表和 North 管理的 LangGraph 检查点表。Redis 负责队列、限流、锁和实时流，详见[系统架构](./architecture.md)。

## 核心关系

下图表示业务关联。当前业务表之间没有显式外键，应用负责关联校验，查询时按[用户身份](./identity-model.md)限定范围。

```mermaid
erDiagram
    users ||--o{ conversation_threads : "会话"
    conversation_threads ||--o| conversation_states : "当前交互"
    conversation_threads ||--o{ agent_runs : "执行"
    conversation_threads ||--o{ agent_run_events : "会话内排序"
    agent_runs ||--o{ agent_run_events : "事件"
    agent_runs ||--o| provider_usage_records : "用量"
    users ||--o{ calendar_entries : "日程"
    users ||--o{ task_items : "任务"
    users ||--o{ voice_transcripts : "转写"
    calendar_entries o|--o{ reminder_deliveries : "日程提醒"
    task_items o|--o{ reminder_deliveries : "任务提醒"
```

## 账号与登录

| 表 | 保存的数据 | 约束或使用方式 |
| --- | --- | --- |
| `users` | 用户名、邮箱、显示名、启用状态 | 用户名唯一，非空邮箱唯一 |
[账号仓储](../../backend/app/repositories/auth_repository.py)在同一行保存密码哈希、时区、语言和当前登录令牌。密码哈希、令牌摘要默认延迟加载。注册和鉴权只返回公开身份字段。

- `password_hash` 保存密码哈希，`timezone` 和 `locale` 保存偏好。
- `token_hash` 有唯一索引，与 `token_expires_at` 同时为空或同时存在。每次登录替换旧令牌，退出时仅清除与请求令牌匹配的记录。
- 认证流程见[身份模型](./identity-model.md)，历史数据转换见[单表迁移](../../backend/alembic/versions/4e692f1b07ad_single_user_table.py)。

## 会话、执行与消息

| 表 | 粒度和约束 |
| --- | --- |
| `conversation_threads` | 一条聊天会话，保存标题、归档状态和摘要。每个用户最多一个未删除的主会话 |
| `conversation_states` | 每个会话最多一行，保存需要校验的日程或任务候选项、问题、版本和过期时间。普通澄清随助手消息保存 |
| `agent_runs` | 一次命令执行，保存状态、时间、错误和消息摘要。同一用户同一会话最多一个未删除的排队中或运行中 Run |
| `agent_run_events` | 一条消息或执行事件，按会话内的 `seq` 排序，`(thread_id, seq)` 唯一 |
| `provider_usage_records` | 每个用户每个 Run 最多一条模型用量结算记录 |

同一用户的非空 `idempotency_key` 在 `agent_runs` 上唯一。提交前按用户和键获取 PostgreSQL 事务锁，重试时校验 `request_hash`，匹配则复用原 Run。清理任务按 Run 创建时间清空过期键和哈希，保留 Run 和消息。

### 聊天页面从哪里读消息

1. [CommandService](../../backend/app/services/command_service.py) 创建 Run，保存可见的 `message.human`，提交成功后再入队。
2. 如果展示文字与执行输入不同，还会写一条 `agent.input`。例如用户点选会议后，界面显示“选择‘产品评审’”，执行输入还会包含用于定位该日程的信息。
3. 助手回复和结果卡片写入 `message.ai`。同一用户同一 Run 的 `message.human` 和 `message.ai` 各最多一条，助手结果可以更新。
4. [消息接口](../../backend/app/api/conversations.py)通过 [ConversationService](../../backend/app/services/conversation_service.py) 调用 [事件仓储](../../backend/app/repositories/run_repository.py)，按用户、会话和 `category = 'message'` 过滤，使用游标分页。工具调用日志和内部执行输入不会作为聊天消息返回。

当前没有独立的 `conversation_messages` 表。表结构见[消息与事件合并迁移](../../backend/alembic/versions/7b2e4d9a1c30_unify_run_events_and_messages.py)。

### LangGraph 检查点保存什么

[Worker](../../backend/app/workers/commands.py) 初始化 North 的 checkpointer。[执行驱动](../../backend/app/agent/run_execution.py) 将会话 ID 传给 `thread_id`，并指定 `checkpoint_ns = dayboard-time-v2`。模型跨轮执行可恢复图状态，其中包含消息、工具调用和中间结果。较早的上下文可能被摘要压缩，详见[上下文与记忆](./agent/context-memory.md)。

[默认配置](../../backend/app/core/config.py)使用 PostgreSQL，未设置专用连接时复用业务数据库。检查点的四张表由 North 管理，详见[存储边界](./architecture.md)。同一轮对话在两处可能有相同文字，但页面分页读取业务事件，模型继续执行读取检查点。清理或重建任何一侧都不能假设另一侧是完整备份。

## 日程、任务、提醒与语音

| 表 | 主要字段与用途 |
| --- | --- |
| `calendar_entries` | 定时日程用开始和结束时间，仅指定日期的日程用 `scheduled_date`。完成和取消分别记录在 `completed_at` 和 `deleted_at` |
| `task_items` | 标题、可选截止时间、提醒配置和任务状态 |
| `reminder_deliveries` | `source_type` 与 `source_id` 指向日程或任务，记录投递、重试与已读状态 |
| `voice_transcripts` | 音频元信息、转写文本、提供方、状态和错误信息 |

日程和任务通过 `row_version` 防止并发覆盖，并记录相关 Run 和操作键。以 Agent 创建带提醒的会议为例，[调度工具服务](../../backend/app/services/scheduling_tool_service.py) 先锁定运行中的 Run 并检查既有回执。新操作会在同一事务写入日程、提醒投递记录、`dayboard.schedule_committed` 事件和助手结果卡片。重复操作可重放已提交的回执。提醒由 Worker 后续投递。详见[工具契约](./agent/tools.md)和[产品模型](./product-model.md)。
