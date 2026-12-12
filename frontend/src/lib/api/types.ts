import type { components } from "./schema";

type Schemas = components["schemas"];

export type Account = Schemas["AccountResponse"];
export type AgentRun = Schemas["AgentRun"];
export type AgentRunStatus = Schemas["AgentRunStatus"];
export type CalendarEntry = Schemas["CalendarEntryView"];
export type CalendarEntryUpdate = Schemas["CalendarEntryUpdateRequest"];
export type CalendarSchedulePage = Schemas["SchedulePage_CalendarEntryView_"];
export type CommandRequest = Schemas["CommandRequest"];
export type CommandRun = Schemas["CommandRunResponse"];
export type ConversationMessage = Schemas["DayboardConversationMessage"];
export type ConversationMessagePage = Schemas["DayboardConversationMessagePage"];
export type ConversationThread = Schemas["ConversationThread"];
export type Login = Schemas["LoginRequest"];
export type Registration = Schemas["RegisterRequest"];
export type Reminder = Schemas["Reminder"];
export type ReminderDelivery = Schemas["ReminderDelivery"];
export type ReminderInboxItem = Schemas["ReminderInboxItem"];
export type ScheduleMutation = Schemas["ScheduleMutationRequest"];
export type ScheduleResultPart = Schemas["ScheduleResultPart"];
export type TaskItem = Schemas["TaskItemView"];
export type TaskItemUpdate = Schemas["TaskItemUpdateRequest"];
export type TaskSchedulePage = Schemas["SchedulePage_TaskItemView_"];
export type VoiceCapabilities = Schemas["VoiceCapabilities"];
export type VoiceStartupMetric = Schemas["VoiceStartupMetricRequest"];
export type VoiceTranscript = Schemas["VoiceTranscript"];
