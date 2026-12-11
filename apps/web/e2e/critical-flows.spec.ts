import { expect, test, type Locator, type Page } from "@playwright/test";
import {
  calendarEntry,
  installApiFixture,
  schedulePart,
  taskItem,
  terminalEvents,
} from "./api-fixture";

async function swipeWorkspace(
  page: Page,
  workspace: Locator,
  direction: "left" | "right",
) {
  const box = await workspace.boundingBox();
  if (!box) throw new Error("Workspace must be visible before swiping");

  const startRatio = direction === "right" ? 0.25 : 0.75;
  const endRatio = direction === "right" ? 0.8 : 0.2;
  const y = box.y + box.height * 0.45;

  await page.mouse.move(box.x + box.width * startRatio, y);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * endRatio, y, { steps: 12 });
  await page.mouse.up();
}

test("register, login, and create a conversation thread", async ({ page }) => {
  const state = await installApiFixture(page, { account: null });
  await page.goto("/dayboard");
  await page.getByRole("button", { name: "注册" }).click();
  await page.getByLabel("用户名").fill("e2e-user");
  await page.getByLabel("密码", { exact: true }).fill("correct-horse-battery");
  await page.getByRole("textbox", { name: "确认密码" }).fill("correct-horse-battery");
  await page.getByRole("button", { name: "创建账号" }).click();
  await expect(page.getByRole("region", { name: "对话", exact: true })).toBeVisible();
  await expect.poll(() => state.threadId).not.toBeNull();

  await page.getByRole("button", { name: "设置" }).click();
  await page.getByRole("button", { name: "退出登录" }).click();
  await page.getByRole("button", { name: "登录", exact: true }).first().click();
  await page.getByLabel("用户名或邮箱").fill("e2e-user");
  await page.getByRole("textbox", { name: "密码" }).fill("correct-horse-battery");
  await page.locator("form").getByRole("button", { name: "登录" }).click();
  await expect(page.getByRole("region", { name: "对话", exact: true })).toBeVisible();
  expect(state.requests.some((request) => request.path === "/api/auth/register")).toBeTruthy();
  expect(state.requests.some((request) => request.path === "/api/auth/login")).toBeTruthy();
  expect(state.requests.filter((request) => request.path === "/api/conversation")).toHaveLength(2);
  await page.reload();
  await expect(page.getByRole("region", { name: "对话", exact: true })).toBeVisible();
});

test("switching between login and registration clears password fields", async ({ page }) => {
  await installApiFixture(page, { account: null });
  await page.goto("/dayboard");

  await page.getByLabel("密码", { exact: true }).fill("login-secret");
  await page.getByRole("button", { name: "注册" }).click();
  await expect(page.getByLabel("密码", { exact: true })).toHaveValue("");
  await page.getByLabel("密码", { exact: true }).fill("registration-secret");
  await page.getByLabel("确认密码", { exact: true }).fill("registration-secret");

  await page.getByRole("button", { name: "登录", exact: true }).first().click();
  await expect(page.getByLabel("密码", { exact: true })).toHaveValue("");
});

test("unavailable voice falls back to typing and examples preserve drafts", async ({ page }) => {
  await installApiFixture(page, { voiceAvailable: false });
  await page.goto("/dayboard");

  const input = page.getByPlaceholder("输入日程或任务");
  const example = page.getByRole("button", { name: "明天上午九点开项目会" });
  await expect(input).toBeEnabled();
  await expect(page.getByRole("button", { name: "切换到语音输入" })).toBeDisabled();
  await expect(example).toBeVisible();

  await input.fill("我的草稿");
  await expect(example).toBeHidden();
  await expect(input).toHaveValue("我的草稿");

  await input.clear();
  await example.click();
  await expect(input).toHaveValue("明天上午九点开项目会");
});

test("language selection updates the UI and survives a reload", async ({ page }) => {
  await page.addInitScript(() => {
    if (!window.localStorage.getItem("dayboard-locale")) {
      window.localStorage.setItem("dayboard-locale", "zh-CN");
    }
  });
  await installApiFixture(page);
  await page.goto("/dayboard");

  await expect(page).toHaveTitle(/Dayboard/);
  await page.getByRole("button", { name: "设置" }).click();
  await expect(page.getByText("版本")).toBeVisible();
  await expect(page.getByText("dev", { exact: true })).toBeVisible();
  const language = page.getByLabel("语言");
  await expect(language).toHaveValue("zh-CN");
  await language.selectOption("en-US");

  await expect(page.locator("html")).toHaveAttribute("lang", "en-US");
  await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible();
  await expect(page.getByText("Version")).toBeVisible();
  await expect(page.getByLabel("Language")).toHaveValue("en-US");
  await expect(page.getByRole("button", { name: "Log out" })).toBeVisible();

  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("lang", "en-US");
  await page.getByRole("button", { name: "Settings" }).click();
  await expect(page.getByLabel("Language")).toHaveValue("en-US");
  await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible();
});

test("conversation history follows the account across devices", async ({ page }) => {
  const state = await installApiFixture(page, {
    threadId: "thread-server-current",
    messages: [{
      id: "message-history",
      thread_id: "thread-server-current",
      run_id: "run-history",
      role: "assistant",
      content: "明天上午九点的跳舞日程已创建。",
      presentation: null,
      created_at: "2026-07-21T08:00:00Z",
    }],
  });
  await page.goto("/dayboard");

  await expect(page.getByText("明天上午九点的跳舞日程已创建。")).toBeVisible();
  expect(state.requests.filter((request) => request.path === "/api/conversation")).toHaveLength(1);
});

test("older conversation messages load when the user scrolls upward", async ({ page }) => {
  const messages = Array.from({ length: 45 }, (_, index) => ({
    id: `paged-history-${index + 1}`,
    thread_id: "thread-paged",
    run_id: `paged-run-${index + 1}`,
    role: "user" as const,
    content: `分页历史消息 ${index + 1}`,
    presentation: null,
    created_at: new Date(Date.UTC(2026, 6, 20, 0, index)).toISOString(),
  }));
  await installApiFixture(page, { messages, threadId: "thread-paged" });
  await page.goto("/dayboard");

  await expect(page.getByText("分页历史消息 45", { exact: true })).toBeVisible();
  await expect(page.getByText("分页历史消息 1", { exact: true })).toHaveCount(0);
  const messageList = page.getByRole("region", { name: "对话记录" });
  await messageList.evaluate((element) => {
    element.scrollTop = 0;
    element.dispatchEvent(new Event("scroll"));
  });

  await expect(page.getByText("分页历史消息 1", { exact: true })).toBeVisible();
  await expect.poll(() => messageList.evaluate((element) => element.scrollTop)).toBeGreaterThan(0);
});

test("multiple arrangements stream into separate schedule cards", async ({ page }) => {
  const first = calendarEntry({ id: "calendar-a", title: "项目晨会" });
  const second = calendarEntry({
    id: "calendar-b",
    title: "客户访谈",
    start_time: "2026-07-21T15:00:00+08:00",
    end_time: "2026-07-21T16:00:00+08:00",
  });
  const parts = [schedulePart(first, "tool-a"), schedulePart(second, "tool-b")];
  const state = await installApiFixture(page);
  state.onCommand = () => ({ events: terminalEvents(parts), parts, persistedText: "安排好了。" });
  await page.goto("/dayboard");
  const input = page.getByPlaceholder("输入日程或任务");
  await input.fill("明天九点开晨会，下午三点做客户访谈");
  await page.getByRole("button", { name: "发送" }).click();
  const results = page.getByLabel("本次安排");
  await expect(results.getByText("项目晨会")).toBeVisible();
  await expect(results.getByText("客户访谈")).toBeVisible();
  await expect(results.getByRole("button", { name: /完成/ })).toHaveCount(0);

  await page.reload();
  const restoredResults = page.getByLabel("本次安排");
  await expect(restoredResults.getByText("项目晨会")).toBeVisible();
  await expect(restoredResults.getByText("客户访谈")).toBeVisible();
});

test("activity merges one call lifecycle but keeps repeated tool calls separate", async ({ page }) => {
  const state = await installApiFixture(page);
  state.onCommand = () => ({
    events: [
      { type: "run_started", data: {} },
      {
        type: "tool_call_started",
        data: {
          content: "正在查找任务",
          activity: {
            call_id: "search-1",
            kind: "tool",
            name: "search_task_items",
            status: "running",
          },
        },
      },
      {
        type: "tool_call_completed",
        data: {
          content: "找到 2 个任务",
          activity: {
            call_id: "search-1",
            duration_ms: 125,
            kind: "tool",
            name: "search_task_items",
            status: "completed",
          },
        },
      },
      {
        type: "tool_call_started",
        data: {
          content: "正在再次查找任务",
          activity: {
            call_id: "search-2",
            kind: "tool",
            name: "search_task_items",
            status: "running",
          },
        },
      },
      {
        type: "tool_call_completed",
        data: {
          content: "没有找到更多任务",
          activity: {
            call_id: "search-2",
            duration_ms: 80,
            kind: "tool",
            name: "search_task_items",
            status: "completed",
          },
        },
      },
      { type: "run_completed", data: { content: "查找完成。", parts: [] } },
    ],
    persistedText: "查找完成。",
  });
  await page.goto("/dayboard");
  const input = page.getByPlaceholder("输入日程或任务");
  await input.fill("帮我查一下任务");
  await page.getByRole("button", { name: "发送" }).click();

  const activity = page.getByRole("region", { name: "处理过程" });
  const disclosure = activity.getByRole("button");
  await expect(disclosure).toHaveAttribute("aria-expanded", "false");
  await disclosure.click();
  await expect(activity.getByText("找到 2 个任务")).toBeVisible();
  await expect(activity.getByText("没有找到更多任务")).toBeVisible();
  await expect(activity.getByText("正在查找任务", { exact: true })).toHaveCount(0);
  await expect(activity.getByText("正在再次查找任务", { exact: true })).toHaveCount(0);
  await expect(activity.locator("li")).toHaveCount(3);
});

test("calendar search streams every match before the assistant summary", async ({ page }) => {
  const first = calendarEntry({ id: "calendar-query-a", title: "明日晨会" });
  const second = calendarEntry({
    id: "calendar-query-b",
    title: "提交材料",
    timing_kind: "anytime",
    scheduled_date: "2026-07-23",
    start_time: null,
    end_time: null,
  });
  const parts = [schedulePart(first, "tool-query"), schedulePart(second, "tool-query")];
  const state = await installApiFixture(page);
  state.onCommand = () => ({
    events: [
      { type: "schedule_items_result", data: { tool_call_id: "tool-query", parts } },
      { type: "run_completed", data: { content: "明天有 2 项日程。", parts } },
    ],
    parts,
    persistedText: "明天有 2 项日程。",
  });
  await page.goto("/dayboard");
  const input = page.getByPlaceholder("输入日程或任务");
  await input.fill("我明天有什么日程");
  await page.getByRole("button", { name: "发送" }).click();

  const results = page.getByLabel("本次安排");
  await expect(results.getByText("明日晨会")).toBeVisible();
  await expect(results.getByText("提交材料")).toBeVisible();
  await expect(
    results.locator("xpath=following-sibling::*").getByText("明天有 2 项日程。"),
  ).toBeVisible();
  await expect(results.getByRole("button", { name: /完成/ })).toHaveCount(0);
});

test("mobile viewport keeps the transparent header visible while chat scrolls", async ({ page }) => {
  const messages = Array.from({ length: 24 }, (_, index) => ({
    id: `history-${index}`,
    thread_id: "thread-existing",
    run_id: `run-${index}`,
    role: "user" as const,
    content: `历史安排 ${index + 1}：这是一条用于验证移动端滚动区域的较长消息。`,
    presentation: null,
    created_at: `2026-07-20T${String(index).padStart(2, "0")}:00:00Z`,
  }));
  await page.setViewportSize({ width: 390, height: 844 });
  await installApiFixture(page, { messages, threadId: "thread-existing" });
  await page.goto("/dayboard");

  await expect(page.locator('meta[name="viewport"]')).toHaveAttribute(
    "content",
    /viewport-fit=cover/,
  );
  await expect(page.locator('meta[name="viewport"]')).toHaveAttribute(
    "content",
    /minimum-scale=1.*maximum-scale=1.*user-scalable=no/,
  );
  const header = page.locator("header").first();
  await expect(header).toBeVisible();
  await expect.poll(() => page.locator("main").evaluate((appShell) => {
    const pageRoot = appShell.parentElement;
    return new Set([
      getComputedStyle(document.documentElement).backgroundColor,
      getComputedStyle(document.body).backgroundColor,
      pageRoot ? getComputedStyle(pageRoot).backgroundColor : "missing",
      getComputedStyle(appShell).backgroundColor,
    ]).size;
  })).toBe(1);
  const messagesRegion = page.getByRole("region", { name: "对话记录" });
  await messagesRegion.evaluate((element) => {
    element.scrollTop = element.scrollHeight;
    element.dispatchEvent(new Event("scroll"));
  });
  await expect.poll(() => header.evaluate((element) => ({
    opacity: getComputedStyle(element).opacity,
    transform: getComputedStyle(element).transform,
  }))).toEqual({ opacity: "1", transform: "none" });
});

test("mobile content swipe switches between conversation and schedule", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await installApiFixture(page);
  await page.goto("/dayboard");
  const workspace = page.locator("[data-active-view]");
  const track = page.locator("[data-view-track]");
  await expect(page.getByRole("region", { name: "对话", exact: true })).toBeVisible();
  await expect.poll(() => track.evaluate((element) => {
    const matrix = new DOMMatrixReadOnly(getComputedStyle(element).transform);
    return matrix.m41;
  })).toBeLessThan(-380);
  await expect.poll(async () => {
    const box = await page.locator("#schedule-panel").boundingBox();
    return box ? box.x + box.width : Number.POSITIVE_INFINITY;
  }).toBeLessThanOrEqual(1);

  await swipeWorkspace(page, workspace, "right");
  await expect(workspace).toHaveAttribute("data-active-view", "schedule");
  await expect(page.getByRole("region", { name: "日程", exact: true })).toBeVisible();

  await expect.poll(() => track.evaluate((element) => {
    const matrix = new DOMMatrixReadOnly(getComputedStyle(element).transform);
    return matrix.m41;
  })).toBeGreaterThan(-10);
  await swipeWorkspace(page, workspace, "left");
  await expect(workspace).toHaveAttribute("data-active-view", "chat");
  await expect(page.getByRole("region", { name: "对话", exact: true })).toBeVisible();
});

test("reload restores history and rejoins an active Run", async ({ page }) => {
  const entry = calendarEntry({ id: "calendar-active", title: "恢复后的日程" });
  const part = schedulePart(entry, "tool-active");
  const state = await installApiFixture(page, {
    activeRun: { id: "run-active", status: "running", last_ai_message: null },
    messages: [{
      id: "history-user",
      thread_id: "thread-existing",
      run_id: "run-old",
      role: "user",
      content: "昨天的历史消息",
      presentation: null,
      created_at: "2026-07-20T08:00:00Z",
    }],
    threadId: "thread-existing",
  });
  state.runs.set("run-active", {
    delayMs: 300,
    events: terminalEvents([part], "恢复执行完成。"),
    parts: [part],
    persistedText: "恢复执行完成。",
  });
  await page.goto("/dayboard");
  await expect(page.getByText("昨天的历史消息")).toBeVisible();
  await expect(page.getByText("恢复后的日程")).toBeVisible();
  expect(state.requests.some((request) => request.path.endsWith("/active-run"))).toBeTruthy();
  expect(state.requests.some((request) => request.path === "/api/runs/run-active/events/stream")).toBeTruthy();
});

test("the now marker follows the selected date with only anytime entries", async ({ page }) => {
  await page.clock.setFixedTime(new Date("2026-07-21T04:00:00Z"));
  await installApiFixture(page, {
    calendars: [calendarEntry({
      title: "整理书架",
      timing_kind: "anytime",
      scheduled_date: "2026-07-21",
      start_time: null,
      end_time: null,
    })],
  });
  await page.goto("/dayboard");
  await page.getByRole("button", { name: "打开日程" }).click();

  const now = page.getByText("现在", { exact: true });
  await expect(page.getByRole("button", { name: /更多 日程: 整理书架/ })).toBeVisible();
  await expect(now).toBeVisible();

  await page.getByLabel("跳转日期").fill("2026-07-22");
  await expect(now).toBeHidden();
});

test("calendar edit uses optimistic versions and can be undone", async ({ page }) => {
  const original = calendarEntry({ title: "产品评审" });
  const state = await installApiFixture(page, { calendars: [original] });
  await page.goto("/dayboard");
  await page.getByRole("button", { name: "打开日程" }).click();
  await page.getByRole("button", { name: /更多 日程: 产品评审/ }).click();
  const detailSheet = page.locator('[data-slot="sheet-content"]');
  await expect(detailSheet).toHaveAttribute("data-side", "bottom");
  await expect(detailSheet).toHaveCSS("bottom", "0px");
  await page.getByRole("button", { name: "修改" }).click();
  await page.getByLabel("标题").fill("产品终审");
  await page.getByRole("button", { name: "保存" }).click();
  await expect(page.getByText("已修改“产品评审”")).toBeVisible();
  await page.getByRole("button", { name: "撤销" }).click();
  await expect(page.getByRole("button", { name: /更多 日程: 产品评审/ })).toBeVisible();

  const updates = state.requests.filter(
    (request) => request.method === "PUT" && request.path === "/api/calendar-entries/calendar-1",
  );
  expect(updates).toHaveLength(2);
  expect((updates[0].body as Record<string, unknown>).expected_row_version).toBe(original.row_version);
  expect((updates[1].body as Record<string, unknown>).expected_row_version).toBe(original.row_version + 1);
});

test("completed task remains visible in the schedule", async ({ page }) => {
  const task = taskItem();
  const state = await installApiFixture(page, { tasks: [task] });
  await page.goto("/dayboard");
  await page.getByRole("button", { name: "打开日程" }).click();

  await page.getByRole("button", { name: "标记完成 待办: 整理资料" }).click();
  const completed = page.getByRole("button", { name: "标记未完成 待办: 整理资料" });
  await expect(completed).toBeVisible();
  await expect(completed).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByText("已完成", { exact: true })).toBeVisible();
  await expect.poll(() => state.tasks[0]?.status).toBe("completed");

  await page.getByRole("button", { name: "标记未完成 待办: 整理资料" }).click();
  const reopened = page.getByRole("button", { name: "标记完成 待办: 整理资料" });
  await expect(reopened).toBeVisible();
  await expect(reopened).toHaveAttribute("aria-pressed", "false");
  await expect.poll(() => state.tasks[0]?.status).toBe("open");

  const listRequests = state.requests.filter(
    (request) => request.method === "GET" && request.path === "/api/task-items",
  );
  expect(listRequests.length).toBeGreaterThan(0);
});

test("clarification choice resumes execution and writes the final item", async ({ page }) => {
  const entry = calendarEntry({ id: "calendar-choice", title: "设计评审" });
  const part = schedulePart(entry, "tool-choice");
  const state = await installApiFixture(page);
  state.onCommand = (_message, fixture, runId) => {
    fixture.clarification = {
      thread_id: fixture.threadId,
      interaction: {
        interaction_type: "dayboard.clarification",
        schema_version: 1,
        source_run_id: runId,
        prompt: "几点进行设计评审？",
        payload: {
          presentation: {
            type: "suggested_choice",
            options: [
              { key: "morning", label: "上午 9 点" },
              { key: "afternoon", label: "下午 2 点" },
            ],
          },
        },
      },
      version: 1,
      expires_at: "2026-07-28T08:00:00Z",
      updated_at: "2026-07-21T08:00:00Z",
    };
    return {
      events: [{
        type: "clarification_requested",
        data: { content: "几点进行设计评审？", parts: [] },
      }],
      persistedText: "几点进行设计评审？",
    };
  };
  state.onClarification = (optionKey) => {
    expect(optionKey).toBe("morning");
    state.calendars.push(entry);
    return { events: terminalEvents([part]), parts: [part], persistedText: "安排好了。" };
  };

  await page.goto("/dayboard");
  const input = page.getByPlaceholder("输入日程或任务");
  await input.fill("安排设计评审");
  await page.getByRole("button", { name: "发送" }).click();
  await expect(page.getByText("几点进行设计评审？")).toBeVisible();
  await page.getByRole("button", { name: "上午 9 点" }).click();
  await expect(page.getByRole("button", { name: /更多 日程: 设计评审/ })).toBeVisible();
  expect(state.calendars).toHaveLength(1);
  expect(state.requests.some((request) => request.path.endsWith("/clarification-responses"))).toBeTruthy();
});

async function installTaskClarification(page: Page) {
  return installApiFixture(page, {
    threadId: "thread-primary",
    messages: [{
      id: "message-clarify-task", thread_id: "thread-primary", run_id: "run-clarify-task",
      role: "assistant", content: "完成哪个周报任务？", presentation: null,
      created_at: "2026-07-21T08:00:00Z",
    }],
    clarification: {
      thread_id: "thread-primary",
      interaction: {
        interaction_type: "dayboard.clarification",
        schema_version: 1,
        source_run_id: "run-clarify-task",
        prompt: "完成哪个周报任务？",
        payload: {
          presentation: {
            type: "task_item_choice",
            options: [
              { key: "candidate_1", title: "整理周报", status: "open" },
              { key: "candidate_2", title: "提交周报", status: "open" },
            ],
          },
        },
      },
      version: 4,
      expires_at: "2099-07-28T08:00:00Z",
      updated_at: "2026-07-21T08:00:00Z",
    },
  });
}

test("task clarification survives reload and submits only the selected option", async ({ page }) => {
  const state = await installTaskClarification(page);
  state.onClarification = (optionKey) => {
    expect(optionKey).toBe("candidate_2");
    return { events: terminalEvents([], "已完成提交周报。"), persistedText: "已完成提交周报。" };
  };
  await page.goto("/dayboard");
  await expect(page.getByRole("button", { name: "整理周报", exact: true })).toBeVisible();
  await page.reload();
  await page.getByRole("button", { name: "提交周报", exact: true }).click();
  await expect(page.getByText("已完成提交周报。", { exact: true })).toBeVisible();
  const submissions = state.requests.filter((request) => request.path.endsWith("/clarification-responses"));
  expect(submissions).toHaveLength(1);
  expect(submissions[0].body).toEqual({ state_version: 4, option_key: "candidate_2" });
  await expect(page.getByRole("button", { name: "整理周报", exact: true })).toHaveCount(0);
});

test("temporary clarification submission failure preserves choices for an idempotent retry", async ({ page }) => {
  await installTaskClarification(page);
  const keys: (string | undefined)[] = [];
  await page.route("**/api/threads/*/clarification-responses", async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    keys.push(route.request().headers()["idempotency-key"]);
    if (keys.length > 1) return route.fallback();
    await route.fulfill({
      status: 503,
      headers: {
        "access-control-allow-origin": "http://127.0.0.1:3100",
        "access-control-allow-credentials": "true",
      },
      json: { error: { code: "COMMAND_QUEUE_UNAVAILABLE" } },
    });
  });
  await page.goto("/dayboard");
  const choice = page.getByRole("button", { name: "提交周报", exact: true });
  await choice.click();
  await expect(page.getByText("服务暂时繁忙，请稍后重试。", { exact: true })).toBeVisible();
  await expect(choice).toBeEnabled();
  await expect(page.getByText("选择“提交周报”", { exact: true })).toHaveCount(0);
  await expect(page.getByText("这个选项已经失效，请重新选择。", { exact: true })).toHaveCount(0);
  await choice.click();
  await expect(page.getByText("已处理完成。", { exact: true })).toBeVisible();
  expect(keys).toEqual([
    "clarification:thread-primary:4:candidate_2",
    "clarification:thread-primary:4:candidate_2",
  ]);
  await expect(page.getByText("选择“提交周报”", { exact: true })).toHaveCount(1);
});

test("a consumed clarification conflict removes old choices without recording a selection", async ({ page }) => {
  const state = await installTaskClarification(page);
  await page.route("**/api/threads/*/clarification-responses", async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    state.clarification = null;
    await route.fulfill({
      status: 409,
      headers: {
        "access-control-allow-origin": "http://127.0.0.1:3100",
        "access-control-allow-credentials": "true",
      },
      json: { error: { code: "CLARIFICATION_CONFLICT" } },
    });
  });
  await page.goto("/dayboard");
  await page.getByRole("button", { name: "提交周报", exact: true }).click();
  await expect(page.getByText("这个选项已经失效，请重新选择。", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "提交周报", exact: true })).toHaveCount(0);
  await expect(page.getByText("选择“提交周报”", { exact: true })).toHaveCount(0);
});

test("accepted clarification with an invalid stream never restores consumed choices", async ({ page }) => {
  const state = await installTaskClarification(page);
  state.onClarification = () => ({
    events: [{ type: "assistant_text_delta", data: { content: 123 } }],
  });
  await page.goto("/dayboard");
  await page.getByRole("button", { name: "提交周报", exact: true }).click();
  await expect(page.getByText("操作已提交，但暂时无法获取执行结果。刷新页面可继续查看，请勿重复提交。", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "提交周报", exact: true })).toHaveCount(0);
  await expect(page.getByText("这个选项已经失效，请重新选择。", { exact: true })).toHaveCount(0);
  await expect(page.getByText("选择“提交周报”", { exact: true })).toHaveCount(1);
  expect(state.requests.filter((request) => request.path.endsWith("/clarification-responses"))).toHaveLength(1);
});

test("fixed audio is transcribed and submitted without a real microphone", async ({ page }) => {
  await page.addInitScript(() => {
    const fixedAudio = new Uint8Array([82, 73, 70, 70, 4, 0, 0, 0, 87, 65, 86, 69]);
    const stream = { getTracks: () => [{ stop: () => undefined }] };
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: { getUserMedia: async () => stream },
    });

    class FixedAudioRecorder {
      static isTypeSupported() { return true; }
      mimeType = "audio/webm";
      ondataavailable: ((event: { data: Blob }) => void) | null = null;
      onerror: (() => void) | null = null;
      onstop: (() => void) | null = null;
      state = "inactive";
      start() { this.state = "recording"; }
      stop() {
        this.state = "inactive";
        this.ondataavailable?.({ data: new Blob([fixedAudio], { type: this.mimeType }) });
        this.onstop?.();
      }
    }
    Object.defineProperty(window, "MediaRecorder", {
      configurable: true,
      value: FixedAudioRecorder,
    });
  });

  const entry = calendarEntry({ id: "calendar-voice", title: "周会" });
  const part = schedulePart(entry, "tool-voice");
  const state = await installApiFixture(page, { voiceAvailable: true });
  state.onCommand = (message) => {
    expect(message).toBe("明天上午九点开周会");
    return { events: terminalEvents([part]), parts: [part], persistedText: "安排好了。" };
  };

  await page.goto("/dayboard");
  const recordButton = page.getByRole("button", { name: "按住说话" });
  await expect(recordButton).toBeEnabled();
  await recordButton.dispatchEvent("pointerdown", { button: 0, pointerId: 1 });
  await expect(page.getByRole("button", { name: /松开发送/ })).toBeVisible();
  await page.getByRole("button", { name: /松开发送/ }).dispatchEvent("pointerup", {
    button: 0,
    pointerId: 1,
  });
  await expect(page.getByRole("button", { name: /更多 日程: 周会/ })).toBeVisible();
  const upload = state.requests.find((request) => request.path === "/api/voice/transcriptions");
  expect(upload?.method).toBe("POST");
  expect(String(upload?.body)).toContain("command-");
  await expect.poll(() => state.requests.some(
    (request) => request.path === "/api/voice/metrics/startup",
  )).toBeTruthy();
  const startupMetric = state.requests.find(
    (request) => request.path === "/api/voice/metrics/startup",
  )?.body as Record<string, unknown>;
  expect(startupMetric.outcome).toBe("recording");
  expect(startupMetric.press_to_recording_ms).toEqual(expect.any(Number));
});

test("voice gesture cancels immediately while requesting and tracks the cancel target", async ({ page }) => {
  await page.addInitScript(() => {
    const fixedAudio = new Uint8Array([82, 73, 70, 70, 4, 0, 0, 0, 87, 65, 86, 69]);
    const stream = { getTracks: () => [{ stop: () => undefined }] };
    let resolveStream: ((value: typeof stream) => void) | null = null;
    let requestCount = 0;
    Object.assign(window, {
      resolveVoiceStream: () => resolveStream?.(stream),
    });
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: {
        getUserMedia: () => {
          requestCount += 1;
          if (requestCount > 1) return Promise.resolve(stream);
          return new Promise<typeof stream>((resolve) => {
            resolveStream = resolve;
          });
        },
      },
    });

    class FixedAudioRecorder {
      static isTypeSupported() { return true; }
      mimeType = "audio/webm";
      ondataavailable: ((event: { data: Blob }) => void) | null = null;
      onerror: (() => void) | null = null;
      onstop: (() => void) | null = null;
      state = "inactive";
      start() { this.state = "recording"; }
      stop() {
        this.state = "inactive";
        this.ondataavailable?.({ data: new Blob([fixedAudio], { type: this.mimeType }) });
        this.onstop?.();
      }
    }
    Object.defineProperty(window, "MediaRecorder", {
      configurable: true,
      value: FixedAudioRecorder,
    });
  });

  const state = await installApiFixture(page, { voiceAvailable: true });
  await page.goto("/dayboard");

  const idleButton = page.getByRole("button", { name: "按住说话" });
  await expect(idleButton).toBeEnabled();
  const initialButtonBounds = await idleButton.boundingBox();
  expect(initialButtonBounds).not.toBeNull();
  await page.mouse.move(
    initialButtonBounds!.x + initialButtonBounds!.width / 2,
    initialButtonBounds!.y + initialButtonBounds!.height / 2,
  );
  await page.mouse.down();
  const requestingButton = page.getByRole("button", { name: "正在连接麦克风" });
  await expect(requestingButton).toBeVisible();
  const requestingCancelTarget = page.getByText("移到这里取消").locator("..");
  const requestingCancelBounds = await requestingCancelTarget.boundingBox();
  expect(requestingCancelBounds).not.toBeNull();
  await page.mouse.move(
    requestingCancelBounds!.x + requestingCancelBounds!.width / 2,
    requestingCancelBounds!.y + requestingCancelBounds!.height / 2,
  );
  await expect(page.getByRole("button", { name: "松开取消" })).toBeVisible();
  await page.mouse.up();
  await expect(idleButton).toBeVisible();
  await page.evaluate(() => (window as typeof window & { resolveVoiceStream: () => void }).resolveVoiceStream());

  await page.mouse.move(
    initialButtonBounds!.x + initialButtonBounds!.width / 2,
    initialButtonBounds!.y + initialButtonBounds!.height / 2,
  );
  await page.mouse.down();
  const recordingButton = page.getByRole("button", { name: /松开发送/ });
  await expect(recordingButton).toBeVisible();
  const cancelTarget = page.getByText("移到这里取消").locator("..");
  const cancelBounds = await cancelTarget.boundingBox();
  const buttonBounds = await recordingButton.boundingBox();
  expect(cancelBounds).not.toBeNull();
  expect(buttonBounds).not.toBeNull();
  await page.mouse.move(
    cancelBounds!.x + cancelBounds!.width / 2,
    cancelBounds!.y + cancelBounds!.height / 2,
  );
  await expect(page.getByRole("button", { name: "松开取消" })).toBeVisible();
  await page.mouse.move(
    buttonBounds!.x + buttonBounds!.width / 2,
    buttonBounds!.y + buttonBounds!.height / 2,
  );
  await expect(page.getByRole("button", { name: /松开发送/ })).toBeVisible();
  await page.mouse.move(
    cancelBounds!.x + cancelBounds!.width / 2,
    cancelBounds!.y + cancelBounds!.height / 2,
  );
  await page.mouse.up();
  await expect(idleButton).toBeVisible();
  expect(state.requests.some((request) => request.path === "/api/voice/transcriptions")).toBeFalsy();
  await expect.poll(() => state.requests.filter(
    (request) => request.path === "/api/voice/metrics/startup",
  ).length).toBe(2);
  const outcomes = state.requests
    .filter((request) => request.path === "/api/voice/metrics/startup")
    .map((request) => (request.body as Record<string, unknown>).outcome);
  expect(outcomes).toEqual(["cancelled", "recording"]);
});

test("unread reminder opens and focuses its schedule item", async ({ page }) => {
  const entry = calendarEntry({ title: "产品评审" });
  const state = await installApiFixture(page, {
    calendars: [entry],
    reminders: [{
      id: "reminder-1",
      user_id: "user-1",
      source_type: "calendar_entry",
      source_id: entry.id,
      channel: "in_app",
      scheduled_for: "2026-07-21T09:50:00+08:00",
      status: "delivered",
      attempt_count: 1,
      next_attempt_at: null,
      delivered_at: "2026-07-21T09:50:00+08:00",
      read_at: null,
      source_occurs_at: entry.start_time!,
      source_title: entry.title,
      source_status: "scheduled",
      can_retry: false,
      provider_message_id: "in_app:reminder-1",
      last_error: null,
      payload: {
        title: entry.title,
        occurs_at: entry.start_time,
        timezone: entry.timezone,
      },
      created_at: "2026-07-21T09:00:00+08:00",
      updated_at: "2026-07-21T09:50:00+08:00",
    }, {
      id: "reminder-deleted",
      user_id: "user-1",
      source_type: "calendar_entry",
      source_id: "calendar-deleted",
      channel: "in_app",
      scheduled_for: "2026-07-20T10:00:00+08:00",
      status: "delivered",
      attempt_count: 1,
      next_attempt_at: null,
      delivered_at: "2026-07-20T10:00:00+08:00",
      read_at: "2026-07-20T10:05:00+08:00",
      source_occurs_at: "2026-07-20T10:00:00+08:00",
      source_title: "已删除日程",
      source_status: "deleted",
      can_retry: false,
      provider_message_id: "in_app:reminder-deleted",
      last_error: null,
      payload: { title: "已删除日程" },
      created_at: "2026-07-20T09:00:00+08:00",
      updated_at: "2026-07-20T10:05:00+08:00",
    }, {
      id: "reminder-pending",
      user_id: "user-1",
      source_type: "calendar_entry",
      source_id: "calendar-future",
      channel: "in_app",
      scheduled_for: "2026-07-24T10:00:00+08:00",
      status: "pending",
      attempt_count: 0,
      next_attempt_at: null,
      delivered_at: null,
      read_at: null,
      source_occurs_at: "2026-07-24T10:00:00+08:00",
      source_title: "未来日程",
      source_status: "scheduled",
      can_retry: false,
      provider_message_id: null,
      last_error: null,
      payload: { title: "未来日程" },
      created_at: "2026-07-21T09:00:00+08:00",
      updated_at: "2026-07-21T09:00:00+08:00",
    }],
  });

  await page.goto("/dayboard");
  await page.getByRole("button", { name: "提醒, 1 条未读" }).click();
  const drawer = page.getByRole("dialog");
  await expect(drawer.getByText("1 条未读")).toBeVisible();
  await expect(drawer.getByText("等待提醒")).toHaveCount(0);
  await expect(drawer.getByRole("button", { name: /已删除日程/ })).toBeDisabled();
  await expect(drawer.getByText("日程 已删除")).toBeVisible();
  await drawer.getByRole("button", { name: /产品评审/ }).click();
  await expect(page.locator("[data-reminder-highlighted='true']")).toContainText("产品评审");
  await expect(page.getByRole("button", { name: "提醒", exact: true })).toBeVisible();
  expect(state.requests.some((request) => request.path === "/api/reminders/reminder-1/read")).toBeTruthy();
});
