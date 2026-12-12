import { expect, test } from "@playwright/test";
import { parseRunEvent } from "../src/features/chat/runEvents";
import { calendarEntry } from "../e2e/api-fixture";
import { runStreamReducer, terminalEventFromRun, type RunStreamState } from "../src/features/chat/runStreamState";
import type { ScheduleResultPart } from "../src/features/schedule/types";
import { baseContentType, extensionForMimeType } from "../src/features/voice/recordingFormats";

function initialState(): RunStreamState {
  return { activityRunId: null, activityState: "idle", messages: [], progress: [], scheduleRevision: 0 };
}

test("repeated cards replace the same entity without mutating prior state", () => {
  const part: ScheduleResultPart = {
    tool_call_id: "tool-1", operation: "calendar_entry_created",
    item: { kind: "calendar", value: calendarEntry() },
  };
  const first = runStreamReducer(initialState(), {
    type: "run_event", runId: "run-1", event: { type: "schedule_result", part },
  });
  const updated = { ...part, item: { kind: "calendar" as const, value: calendarEntry({ title: "新标题", row_version: 2 }) } };
  const next = runStreamReducer(first, {
    type: "run_event", runId: "run-1", event: { type: "schedule_results", parts: [updated] },
  });
  expect(next.messages[0].parts).toEqual([updated]);
  expect(next.scheduleRevision).toBe(1);
  expect(first.messages[0].parts).toEqual([part]);
});

test("terminal state settles pending activity and authoritative parts replace streamed cards", () => {
  const state: RunStreamState = {
    ...initialState(), activityState: "running",
    progress: [{ id: "tool-1", eventType: "tool_call_started", text: "处理中", kind: "tool", state: "running" }],
  };
  const next = runStreamReducer(state, {
    type: "run_event", runId: "run-1", event: { type: "failed", content: "失败", parts: [] },
  });
  expect(next.activityState).toBe("failed");
  expect(next.progress[0].state).toBe("failed");
  expect(next.messages[0].parts).toEqual([]);
  expect(terminalEventFromRun("needs_clarification", null)).toEqual({ type: "clarification", content: null });
  expect(terminalEventFromRun("running", null)).toBeNull();
});

test("audio formats normalize MIME parameters and choose matching file extensions", () => {
  expect(baseContentType(" Audio/WEBM;codecs=opus")).toBe("audio/webm");
  expect(extensionForMimeType("audio/mp4;codecs=mp4a")).toBe("m4a");
  expect(extensionForMimeType("audio/ogg;codecs=opus")).toBe("ogg");
});

test("ordinary clarification keeps suggested replies on the assistant message", () => {
  const event = parseRunEvent("clarification_requested", JSON.stringify({
    content: "上午还是下午？", parts: [], suggestions: ["上午", "下午"],
  }));
  const next = runStreamReducer(initialState(), { type: "run_event", runId: "run-1", event });
  expect(next.messages[0].suggestions).toEqual(["上午", "下午"]);
  expect(next.messages[0].runId).toBe("run-1");
});
