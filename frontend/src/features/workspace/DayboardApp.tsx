"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  CalendarDays,
  MessageCircle,
} from "lucide-react";
import { useI18n } from "@/i18n";
import { AuthBoundary } from "@/features/auth/AuthBoundary";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/features/auth/AuthProvider";
import { userFacingApiError } from "@/lib/api/client";
import { RunActivityTimeline } from "@/features/chat/RunActivityTimeline";
import { ConversationBootstrapNotice } from "@/features/chat/ConversationBootstrapNotice";
import { ChatMessageList } from "@/features/chat/ChatMessageList";
import { useConversationSession } from "@/features/chat/useConversationSession";
import { Composer, type InputMode } from "@/features/chat/Composer";
import { ConversationSuggestions } from "@/features/chat/ConversationSuggestions";
import { SchedulePanel } from "@/features/schedule/SchedulePanel";
import { ScheduleSettingsDrawer } from "@/features/schedule/ScheduleSettingsDrawer";
import { ScheduleUndoToast } from "@/features/schedule/ScheduleUndoToast";
import { ReminderCenter } from "@/features/reminders/ReminderCenter";
import type { ReminderFocusTarget } from "@/features/reminders/types";
import type { ScheduleChange } from "@/features/schedule/types";
import { MobileViewPager, type PrimaryView } from "./MobileViewPager";
import styles from "@/app/page.module.css";

type UndoNotice = NonNullable<ScheduleChange["undo"]> & {
  id: string;
  busy: boolean;
  error: string | null;
};

function ChatHome() {
  const { t, locale } = useI18n();
  const { account, logout } = useAuth();
  const {
    activeRunId,
    activityRunId,
    activityState,
    bootstrapError,
    cancelActiveRun,
    chooseClarification,
    conversationState,
    hasOlderMessages,
    isSubmitting,
    isLoadingOlderMessages,
    isThreadBootstrapping,
    loadOlderMessages,
    markScheduleChanged,
    messages,
    progress: activeProgress,
    retryBootstrap,
    scheduleRevision,
    submitCommand,
    threadId,
  } = useConversationSession();
  const [input, setInput] = useState("");
  const [activeView, setActiveView] = useState<PrimaryView>("chat");
  const [inputMode, setInputMode] = useState<InputMode>("voice");
  const [undoNotice, setUndoNotice] = useState<UndoNotice | null>(null);
  const [reminderFocus, setReminderFocus] = useState<ReminderFocusTarget | null>(null);
  const messagesRef = useRef<HTMLElement>(null);

  const timezone = account?.timezone ?? "Asia/Shanghai";

  useEffect(() => {
    if (!undoNotice || undoNotice.busy) return;
    const timeout = window.setTimeout(() => setUndoNotice(null), 6000);
    return () => window.clearTimeout(timeout);
  }, [undoNotice]);

  const lastMessage = messages.at(-1);
  useEffect(() => {
    const frame = window.requestAnimationFrame(() => {
      const container = messagesRef.current;
      if (container) container.scrollTop = container.scrollHeight;
    });
    return () => window.cancelAnimationFrame(frame);
  }, [conversationState, isSubmitting, lastMessage?.id, lastMessage?.parts, lastMessage?.text]);

  function handleScheduleChanged(change?: ScheduleChange) {
    markScheduleChanged();
    if (change?.undo) {
      setUndoNotice({
        ...change.undo,
        id: crypto.randomUUID(),
        busy: false,
        error: null,
      });
    }
  }

  function openReminderSource(target: Omit<ReminderFocusTarget, "requestId">) {
    setReminderFocus({ ...target, requestId: Date.now() });
    setActiveView("schedule");
  }

  async function handleUndo() {
    const notice = undoNotice;
    if (!notice || notice.busy) return;
    setUndoNotice({ ...notice, busy: true, error: null });
    try {
      await notice.run();
      markScheduleChanged();
      setUndoNotice(null);
    } catch (error) {
      setUndoNotice((current) => current?.id === notice.id
        ? {
            ...current,
            busy: false,
            error: userFacingApiError(error, t("workspace.undoFailed"), locale),
          }
        : current);
    }
  }

  const selectView = useCallback((view: PrimaryView) => {
    setActiveView(view);
    if (view === "schedule") markScheduleChanged();
  }, [markScheduleChanged]);

  return (
    <div className={styles.page}>
      <main className={styles.appShell}>
        <header className={styles.appHeader}>
          <div className={styles.headerLeading}>
            <Button
              aria-label={activeView === "chat" ? t("workspace.openSchedule") : t("workspace.backToConversation")}
              className={styles.floatingHeaderButton}
              onClick={() => selectView(activeView === "chat" ? "schedule" : "chat")}
              size="icon"
              title={activeView === "chat" ? t("workspace.schedule") : t("workspace.conversation")}
              type="button"
              variant="ghost"
            >
              {activeView === "chat" ? (
                <CalendarDays aria-hidden="true" size={18} />
              ) : (
                <MessageCircle aria-hidden="true" size={18} />
              )}
            </Button>
          </div>
          <h1 className={styles.brand}>Dayboard</h1>
          <div className={styles.headerTrailing}>
            <ReminderCenter onOpenSource={openReminderSource} timezone={timezone} />
            <ScheduleSettingsDrawer
              accountName={account?.display_name || account?.username || t("workspace.user")}
              onLogout={() => void logout()}
              timezone={timezone}
            />
          </div>
        </header>

        <MobileViewPager
          activeView={activeView}
          className={styles.workspace}
          onSelectView={selectView}
          trackClassName={styles.workspaceTrack}
        >
          <>
            <section
              aria-label={t("workspace.conversationRegion")}
              aria-hidden={activeView !== "chat"}
              className={styles.chatPane}
              id="chat-panel"
              inert={activeView !== "chat"}
              role="region"
            >
              <ChatMessageList
                conversationState={conversationState}
                hasOlderMessages={hasOlderMessages}
                isLoadingOlderMessages={isLoadingOlderMessages}
                isSubmitting={isSubmitting}
                messages={messages}
                onChanged={handleScheduleChanged}
                onSuggestion={(text) => void submitCommand(text)}
                onClarificationChoice={(optionKey) => void chooseClarification(optionKey)}
                onLoadOlderMessages={() => void loadOlderMessages()}
                scrollRef={messagesRef}
                timezone={timezone}
              />

              <div className={styles.composerDock}>
                {bootstrapError ? (
                  <ConversationBootstrapNotice
                    busy={isThreadBootstrapping}
                    error={bootstrapError}
                    onRetry={retryBootstrap}
                  />
                ) : null}
                {!isSubmitting && !input && threadId && messages.length === 1 && messages[0].id === "welcome" ? (
                  <ConversationSuggestions
                    onSelect={(text) => {
                      setInput(text);
                      setInputMode("text");
                    }}
                  />
                ) : null}
                <RunActivityTimeline
                  runId={activityRunId ?? activeRunId}
                  state={activityState}
                  steps={activeProgress}
                />
                <Composer
                  activeRunId={activeRunId}
                  disabled={!threadId || isThreadBootstrapping}
                  inputMode={inputMode}
                  isSubmitting={isSubmitting}
                  onCancelRun={() => void cancelActiveRun()}
                  onChange={setInput}
                  onInputModeChange={setInputMode}
                  onSubmit={(text) => {
                    if (!text.trim() || isSubmitting || !threadId) return;
                    setInput("");
                    void submitCommand(text);
                  }}
                  value={input}
                />
              </div>
            </section>

            <div
              aria-label={t("workspace.scheduleRegion")}
              aria-hidden={activeView !== "schedule"}
              className={styles.schedulePane}
              id="schedule-panel"
              inert={activeView !== "schedule"}
              role="region"
            >
              <SchedulePanel
                active={activeView === "schedule"}
                focusTarget={reminderFocus}
                key={reminderFocus?.requestId ?? "schedule"}
                onChanged={handleScheduleChanged}
                refreshKey={scheduleRevision}
                timezone={timezone}
              />
            </div>
          </>
        </MobileViewPager>

        {undoNotice ? (
          <ScheduleUndoToast
            busy={undoNotice.busy}
            error={undoNotice.error}
            label={undoNotice.label}
            onUndo={() => void handleUndo()}
          />
        ) : null}
      </main>
    </div>
  );
}

export function DayboardApp() {
  return (
    <AuthBoundary>
      <ChatHome />
    </AuthBoundary>
  );
}
