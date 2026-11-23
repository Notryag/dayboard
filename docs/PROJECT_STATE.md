# 项目状态

本文件有意保持简短，是面向发布的摘要，而不是架构文档或实现过程记录。当前事实位于 [current](./current/README.md)，决策位于
[adr](./adr/README.md)，已过期的计划位于 [archive](./archive/README.md)。

## 当前版本

- 开发线：`0.3.x`；最近记录的部署标签：`v0.3.25`（本次整理未核验线上版本）。
- 产品：位于 `dayboard.selfapi.art` 根路径的自助式 Dayboard Web 应用，提供同站点 FastAPI API。
- 运行时：由 Docker Compose 管理 PostgreSQL、Redis、FastAPI、arq Worker 和 Next.js。
- 调度策略：任何可解析的日期或时间都会创建日历条目；仅日期条目使用原生 `anytime` 形状；没有时间锚点的操作会创建任务。
- 实时执行：North `RunExecutor` 通过 Redis Streams 发布规范化分块；FastAPI 暴露投影后的 SSE 事件；PostgreSQL 保存权威 Run 和会话状态。
- 前端：Next.js、OpenAPI 生成的 `openapi-fetch`、TanStack Query、shadcn/ui 原语，以及经过验证的可区分 Run 事件 reducer。

## 已完成

- 密码认证、服务器会话、密码恢复、用户隔离和端点限流。
- 日历/任务的自然语言调度、结构化澄清、乐观并发、幂等写入和持久化提醒中心。
- PostgreSQL 权威的 Thread/Run 生命周期、Redis Streams 重放、取消与恢复、提供商用量记录。
- North 与 agent_platform 独立，Dayboard 拥有产品策略、适配器和 composition root。边界见[模块图](./current/module-map.md)。
- 响应式会话/日视图、直接调度编辑、语音录制和转写、深色模式。
- OpenAPI 漂移、数据库 schema 漂移、PostgreSQL API 和关键浏览器流程质量门禁；版本化中文调度 [Agent Eval](./guides/agent-eval.md)。
- 每日本地 PostgreSQL 备份及恢复演练。

## 下一里程碑

架构加固和公开发布完成：

1. 使用非敏感中文调度短语完成 Chrome 和 Safari 语音验收。
2. 提供商预算窗口允许后，完成相对日期、提醒以及变更/取消流程的实时 Agent 验收。
3. 测量 Northgate 提示词缓存效果，只有所有生产流量都在无直接提供商回退的情况下使用 gateway 后，才将范围化 provider-token 策略移入 gateway。
4. 添加加密的异地主机 PostgreSQL 备份复制，并演练从该副本恢复。

详细的进行中 token 和 gateway 工作记录在[路线图](./plans/roadmap.md)中。

## 已知问题

- 已安装 PWA 的后台通知有意延后；浏览器 Notifications 要求已认证 Web 应用处于活动状态。
- 模型成本与澄清调用次数的历史测量见 [Token 优化记录](./records/agent-token-optimization-history.md)，发布时需重新验证。
- Dayboard 仍负责 provider-token 准入；Northgate 尚未为所有流量执行租户/用户/模型范围预算。
- 调度默认使用可信的 `Asia/Shanghai`；不支持显式外国时区转换。
- 浏览器语音行为有提供商 smoke 覆盖，但尚未覆盖完整 Chrome/Safari 发布矩阵。
- 正在进行的 ASR 请求中 API 进程突然终止，可能使审计转写停留在 `processing`；普通请求取消会完成为 `failed`，但过期进程恢复要等 Voice 执行迁移到持久化异步生命周期后进行。
- 密码重置邮件在 token 事务提交后尽力投递。并发重置请求可能乱序投递；在引入持久化邮件 Outbox 前，只有最新 token 保持有效。
- Worker 在 Provider Usage 结算前硬退出可能遗漏汇总；在 PostgreSQL 提交后但 Redis 预算协调前崩溃，可能使预留值不准确；持久化使用量恢复仍待完成。
- 备份仅在本地主机；加密异地主机复制待完成。

## 发布检查

在打标签或部署发布版本前：

- [ ] 确认 `main` 包含预期迁移和生成的 OpenAPI schema。
- [ ] 在 `apps/web` 中运行 `npm run api:types:check`、`npm run lint`、`npm run typecheck` 和 `npm run build`。
- [ ] 针对名称以 `_test` 结尾的数据库运行 Ruff 和完整 PostgreSQL API 套件。
- [ ] 在不使用截图或真实麦克风的情况下运行关键 Playwright E2E 套件。
- [ ] 针对测试数据库运行 Alembic upgrade，并检查新迁移生成的 SQL。
- [ ] 当变更影响提示词/工具行为时，运行定向 Agent 验收程序。
- [ ] 在重新创建容器前构建替换 Docker 镜像。
- [ ] 验证 API、Worker、PostgreSQL 和 Redis 健康状态以及根路径 `/` HTTP 响应。
- [ ] 确认备份为最新，且不要使用 `docker compose down -v`。

命令和回滚流程见 [operations/deploy.md](./operations/deploy.md)；测试策略见
[engineering-guidelines.md](./engineering-guidelines.md)。
