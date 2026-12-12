import type { ScheduleDisplayItem, ScheduleResultPart } from "@/features/schedule/types";
import { getMessage, type Locale } from "@/i18n/messages";

import type { RunActivityStep } from "./runActivity";

const progressLabels = {
  run_created: "chat.progressQueued",
  run_started: "chat.progressProcessing",
  tool_call_started: "chat.progressAction",
  tool_call_completed: "chat.progressDone",
  tool_call_error: "chat.progressFailed",
} as const;

const scheduleOperations = new Set<ScheduleResultPart["operation"]>([
  "calendar_entry_created",
  "calendar_entry_found",
  "calendar_entry_rescheduled",
  "calendar_entry_cancelled",
  "task_item_created",
  "task_item_found",
  "task_item_updated",
]);

function isScheduleOperation(value: unknown): value is ScheduleResultPart["operation"] {
  return typeof value === "string"
    && scheduleOperations.has(value as ScheduleResultPart["operation"]);
}

type TerminalEvent = {
  type: "completed" | "failed" | "cancelled" | "clarification";
  content: string | null;
  parts?: ScheduleResultPart[];
  suggestions?: string[];
};

export type RunEvent =
  | { type: "assistant_delta"; delta: string }
  | { type: "schedule_result"; part: ScheduleResultPart }
  | { type: "schedule_results"; parts: ScheduleResultPart[] }
  | { type: "progress"; step: RunActivityStep }
  | { type: "replay_gap" }
  | TerminalEvent;

export const runEventNames = [
  ...Object.keys(progressLabels),
  "assistant_text_delta",
  "stream_replay_gap",
  "schedule_item_result",
  "schedule_items_result",
  "run_completed",
  "clarification_requested",
  "run_failed",
  "run_cancelled",
] as const;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function scheduleItem(value: unknown): ScheduleDisplayItem | null {
  if (!isRecord(value) || (value.kind !== "calendar" && value.kind !== "task")) return null;
  if (!isRecord(value.value) || typeof value.value.id !== "string") return null;
  return value as ScheduleDisplayItem;
}

function schedulePart(value: unknown): ScheduleResultPart | null {
  if (!isRecord(value)) return null;
  const item = scheduleItem(value.item);
  if (
    typeof value.tool_call_id !== "string"
    || !isScheduleOperation(value.operation)
    || !item
  ) {
    return null;
  }
  const operationMatchesItem = item.kind === "calendar"
    ? value.operation.startsWith("calendar_entry_")
    : value.operation.startsWith("task_item_");
  if (!operationMatchesItem) return null;
  return {
    tool_call_id: value.tool_call_id,
    operation: value.operation,
    item,
  };
}

export function parseScheduleResultParts(value: unknown): ScheduleResultPart[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((candidate) => {
    const part = schedulePart(candidate);
    return part ? [part] : [];
  });
}

function terminalParts(payload: Record<string, unknown>): ScheduleResultPart[] | undefined {
  if (payload.parts === undefined) return undefined;
  if (!Array.isArray(payload.parts)) throw new Error("Run terminal parts must be an array");
  const parts = payload.parts.map(schedulePart);
  if (parts.some((part) => part === null)) throw new Error("Invalid schedule result in Run event");
  return parts as ScheduleResultPart[];
}

export function parseRunEvent(eventName: string, rawData: string, locale: Locale = "zh-CN"): RunEvent {
  let value: unknown;
  try {
    value = JSON.parse(rawData);
  } catch {
    throw new Error(`Invalid JSON for Run event: ${eventName}`);
  }
  if (!isRecord(value)) throw new Error(`Invalid payload for Run event: ${eventName}`);

  if (eventName in progressLabels) {
    const fallback = getMessage(locale, progressLabels[eventName as keyof typeof progressLabels]);
    const useContent = eventName !== "run_created" && eventName !== "run_started";
    const activity = isRecord(value.activity) ? value.activity : null;
    const kind = activity?.kind === "subagent" ? "subagent"
      : activity?.kind === "tool" ? "tool"
        : "run";
    const callId = typeof activity?.call_id === "string" ? activity.call_id : null;
    const taskId = typeof activity?.task_id === "string" ? activity.task_id : null;
    const durationMs = typeof activity?.duration_ms === "number" && activity.duration_ms >= 0
      ? activity.duration_ms
      : undefined;
    const name = typeof activity?.name === "string" ? activity.name : undefined;
    const status = eventName === "tool_call_error" ? "failed"
      : eventName === "tool_call_completed" ? "completed"
        : "running";
    return {
      type: "progress",
      step: {
        id: kind === "subagent" && taskId
          ? `subagent:${taskId}`
          : kind === "tool" && callId
            ? `tool:${callId}`
            : kind === "run"
              ? "run"
              : `legacy:${eventName}`,
        eventType: eventName,
        text: useContent && typeof value.content === "string" ? value.content : fallback,
        kind,
        state: status,
        ...(name ? { name } : {}),
        ...(taskId ? { taskId } : {}),
        ...(durationMs !== undefined ? { durationMs } : {}),
      },
    };
  }
  if (eventName === "assistant_text_delta" && typeof value.delta === "string") {
    return { type: "assistant_delta", delta: value.delta };
  }
  if (eventName === "schedule_item_result") {
    const part = schedulePart(value);
    if (part) return { type: "schedule_result", part };
  }
  if (eventName === "schedule_items_result") {
    if (!Array.isArray(value.parts)) throw new Error("Schedule results must be an array");
    const parts = value.parts.map(schedulePart);
    if (parts.some((part) => part === null)) throw new Error("Invalid schedule search result");
    return { type: "schedule_results", parts: parts as ScheduleResultPart[] };
  }
  if (eventName === "stream_replay_gap") return { type: "replay_gap" };

  const terminalType = {
    run_completed: "completed",
    clarification_requested: "clarification",
    run_failed: "failed",
    run_cancelled: "cancelled",
  }[eventName] as TerminalEvent["type"] | undefined;
  if (terminalType) {
    return {
      type: terminalType,
      content: typeof value.content === "string" ? value.content : null,
      parts: terminalParts(value),
      ...(terminalType === "clarification" && Array.isArray(value.suggestions)
        && value.suggestions.every((item) => typeof item === "string" && item.trim())
        ? { suggestions: value.suggestions }
        : {}),
    } as TerminalEvent;
  }
  throw new Error(`Invalid payload for Run event: ${eventName}`);
}

export function isTerminalRunEvent(event: RunEvent): event is TerminalEvent {
  return ["completed", "failed", "cancelled", "clarification"].includes(event.type);
}
