# 项目整理记录（已归档）

状态：已完成，2026-11-23。本文件是历史记录，不作为实现指导。保持产品行为、事务、鉴权、幂等和事件顺序；不增加后端层级。

## 实施与验收

- [x] API 按健康检查、提醒、调度、会话、命令、Run 和语音拆分同层路由；统一命令入队处理和幂等键约束。验证 OpenAPI 和受影响的 API 测试。
- [x] Agent 工件复用调度查询的类型化展示投影，保留模型专用简短回执。验证工具契约。
- [x] CI 与发布复用质量工作流，补全路径触发范围和部署静态检查。
- [x] 测试 fixture 延迟加载基础设施，明确纯单元和 PostgreSQL 测试入口，处理平台专属检查。
- [x] 精简 PROJECT_STATE，修正文档中的过期事实并链接权威说明。
- [x] 前端分离 Run 状态归约与传输、录音格式与资源生命周期；验证类型、lint 和关键状态行为。

## 验证结果

- Dayboard 后端完整回归通过 323 项，另有 1 项 POSIX 文件权限测试在 Windows 跳过。Agent Platform 的 21 项测试全部通过。
- 共享展示模型将新工件的 UTC 后缀规范为 `Z`。工件测试验证解析后的时刻和 UTC 偏移，已有的 `+00:00` 时间戳也符合该契约。
- Web 的 3 项状态及录音格式测试和 23 项关键浏览器流程通过。Lint、类型检查、OpenAPI 类型漂移检查和 Next.js 生产构建均通过。
- `uv sync --locked --check` 通过。测试数据库的 `alembic check` 未发现 schema 漂移。
- 对照整理前的 OpenAPI：仅已有 Thread 命令和澄清响应增加幂等键 1–200 字符约束，路径、operation ID、请求/响应模型均保留。
- Ruff、架构依赖检查、工作流 YAML 解析、四种 Compose 组合与部署脚本 Bash 语法检查通过。Windows 检查脚本时仅在传入 Bash 的内存内容中规范化 CRLF。
- 当前模块归属见 [模块图](../current/module-map.md)，执行方法见 [本地验证](../guides/testing.md)。未触发远程 GitHub Actions、发布、部署或实时模型调用。

测试整理同时修复了两个缺少 receipt event store 的过期 fake，消除了日志测试对 FastAPI 导入副作用的依赖。直接访问 PostgreSQL 的检查点测试显式标记为 postgres；Windows 使用 Selector 事件循环和默认 IPv4 回环地址。pytest-asyncio 最低版本与已锁定的 1.4.0 对齐，依赖实际版本不变。
