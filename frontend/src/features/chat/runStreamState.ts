import { getMessage } from "@/i18n/messages";
import type { ScheduleResultPart } from "@/features/schedule/types";
import type { AgentRunStatus } from "@/lib/api/types";
import type { ChatMessage } from "./ChatMessageList";
import { type ConversationMessage, upsertAssistantMessage } from "./conversationMessages";
import { parseScheduleResultParts, type RunEvent } from "./runEvents";
import { type RunActivityState, type RunActivityStep, settleRunActivitySteps, upsertRunActivityStep } from "./runActivity";

export type RunStreamState = {
  activityRunId: string | null;
  activityState: RunActivityState;
  messages: ChatMessage[];
  progress: RunActivityStep[];
  scheduleRevision: number;
};

export type RunStreamAction =
  | { type: "messages_replaced"; messages: ChatMessage[] }
  | { type: "messages_prepended"; messages: ChatMessage[] }
  | { type: "message_appended"; message: ChatMessage }
  | { type: "progress_reset" }
  | { type: "activity_failed" }
  | { type: "run_result_received"; runId: string; text: string }
  | { type: "schedule_changed" }
  | { type: "run_event"; event: RunEvent; runId: string }
  | { type: "stream_replayed"; runId: string; message: ConversationMessage };

export const terminalStatuses = new Set<AgentRunStatus>([
  "needs_clarification",
  "completed",
  "failed",
  "cancelled",
]);

function reduceRunEvent(
  state: RunStreamState,
  action: Extract<RunStreamAction, { type: "run_event" }>,
): RunStreamState {
  const { event, runId } = action;
  switch (event.type) {
    case "progress":
      return {
        ...state,
        activityRunId: runId,
        activityState: "running",
        progress: upsertRunActivityStep(state.progress, event.step),
      };
    case "assistant_delta":
      return {
        ...state,
        messages: upsertAssistantMessage(state.messages, runId, (message) => ({
          ...message,
          text: message.text + event.delta,
        })),
      };
    case "schedule_result":
      return {
        ...state,
        messages: upsertAssistantMessage(state.messages, runId, (message) => ({
          ...message,
          parts: mergeScheduleParts(message.parts ?? [], [event.part]),
        })),
        scheduleRevision: state.scheduleRevision + 1,
      };
    case "schedule_results":
      return {
        ...state,
        messages: upsertAssistantMessage(state.messages, runId, (message) => ({
          ...message,
          parts: mergeScheduleParts(message.parts ?? [], event.parts),
        })),
      };
    case "completed":
    case "failed":
    case "cancelled":
    case "clarification": {
      const activityState = event.type === "failed" ? "failed"
        : event.type === "cancelled" ? "cancelled"
          : "completed";
      return {
        ...state,
        activityRunId: runId,
        activityState,
        progress: settleRunActivitySteps(state.progress, activityState),
        ...(event.parts || event.suggestions
          ? {
              messages: upsertAssistantMessage(state.messages, runId, (message) => ({
                ...message,
                parts: event.parts ?? message.parts,
                suggestions: event.suggestions,
              })),
            }
          : {}),
      };
    }
    case "replay_gap":
      return state;
  }
}

function mergeScheduleParts(
  current: ScheduleResultPart[],
  incoming: ScheduleResultPart[],
): ScheduleResultPart[] {
  const merged = [...current];
  for (const part of incoming) {
    const index = merged.findIndex(
      (candidate) => candidate.item.kind === part.item.kind
        && candidate.item.value.id === part.item.value.id,
    );
    if (index === -1) merged.push(part);
    else merged[index] = part;
  }
  return merged;
}

export function runStreamReducer(state: RunStreamState, action: RunStreamAction): RunStreamState {
  switch (action.type) {
    case "messages_replaced":
      return { ...state, messages: action.messages };
    case "messages_prepended": {
      const existing = new Set(state.messages.map((message) => message.id));
      return {
        ...state,
        messages: [
          ...action.messages.filter((message) => !existing.has(message.id)),
          ...state.messages,
        ],
      };
    }
    case "message_appended":
      return { ...state, messages: [...state.messages, action.message] };
    case "progress_reset":
      return { ...state, activityRunId: null, activityState: "idle", progress: [] };
    case "activity_failed":
      return {
        ...state,
        activityState: "failed",
        progress: settleRunActivitySteps(state.progress, "failed"),
      };
    case "run_result_received":
      return {
        ...state,
        messages: upsertAssistantMessage(state.messages, action.runId, (message) => ({
          ...message,
          text: action.text,
        })),
      };
    case "schedule_changed":
      return { ...state, scheduleRevision: state.scheduleRevision + 1 };
    case "run_event":
      return reduceRunEvent(state, action);
    case "stream_replayed":
      return {
        ...state,
        messages: upsertAssistantMessage(state.messages, action.runId, (message) => ({
          ...message,
          text: action.message.content,
          suggestions: action.message.presentation?.payload.suggestions ?? undefined,
          parts: action.message.presentation === null
            ? message.parts
            : parseScheduleResultParts(action.message.presentation.payload.parts),
        })),
      };
  }
}

export function terminalFallback(event: RunEvent, locale: "zh-CN" | "en-US") {
  if (event.type === "failed") return getMessage(locale, "chat.requestFailed");
  if (event.type === "cancelled") return getMessage(locale, "chat.cancelled");
  return getMessage(locale, "chat.completed");
}

export function terminalEventFromRun(
  status: AgentRunStatus,
  content: string | null | undefined,
): RunEvent | null {
  const normalizedContent = content ?? null;
  if (status === "completed") return { type: "completed", content: normalizedContent };
  if (status === "needs_clarification") {
    return { type: "clarification", content: normalizedContent };
  }
  if (status === "failed") return { type: "failed", content: normalizedContent };
  if (status === "cancelled") return { type: "cancelled", content: normalizedContent };
  return null;
}
