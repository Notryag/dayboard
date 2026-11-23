# 本地验证

执行时机和范围遵循[工程指南](../engineering-guidelines.md#测试策略)。以下命令在 `apps/api` 中运行。

- `uv run pytest -q -m unit`：不使用数据库 fixture 的测试。
- `uv run pytest -q -m postgres`：使用 PostgreSQL fixture 的持久化、API 和工具测试。
- `uv run pytest -q tests/test_commands_api.py`：按受影响契约选择文件。

根 `conftest.py` 在加载应用前验证 `TEST_DATABASE_URL`，数据库名必须以 `_test` 结尾，并覆盖 `DATABASE_URL`。`dayboard_test_fixtures.py` 只在请求 fixture 时加载数据库和 FastAPI 应用；`postgres`/`unit` 标记由 fixture 依赖闭包自动分配，直接访问 PostgreSQL 的测试另显式标记 `postgres`。Windows 测试使用兼容 psycopg 的 Selector 事件循环。标记控制执行选择，并不阻止 pytest 收集其他模块。

持久化测试前，在仓库根目录运行 `docker compose ps` 确认 PostgreSQL 和 Redis 健康。创建独立测试数据库后，以该数据库为 `DATABASE_URL` 执行 `uv run alembic upgrade head`。测试会删除测试库内的数据，禁止使用产品数据库；同一测试数据库不要并行运行多份套件。

Web 在 `apps/web` 中执行 `npm run lint`、`npm run typecheck`。API schema 先由 `apps/api/scripts/export_openapi.py` 导出，再设置 `OPENAPI_URL` 为该文件路径，执行 `npm run api:types:check`；更新时执行 `npm run api:types`。脚本同时支持 Windows 和 Linux。

`npm run test:unit` 使用已有 Playwright runner 验证纯状态与格式函数，不启动浏览器或 Web 服务。`npm run test:e2e` 验证真实页面与确定性 API fixture。
