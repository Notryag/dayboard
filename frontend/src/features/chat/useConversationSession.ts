"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useI18n } from "@/i18n";
import { apiBaseUrl, userFacingApiError } from "@/lib/api/client";
import {
  cancelRun,
  createCommandRun,
  getActiveRun,
  getPrimaryConversation,
  getThreadMessages,
} from "./api";
import { createMessage, initialMessages, persistedMessage } from "./conversationMessages";
import { useRunStream } from "./useRunStream";

export function useConversationSession() {
  const { locale, t } = useI18n();
  const apiUrl = useMemo(() => apiBaseUrl(), []);
  const {
    state: { activityRunId, activityState, messages, progress, scheduleRevision },
    dispatch,
    followRun,
  } = useRunStream(apiUrl);
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [bootstrapAttempt, setBootstrapAttempt] = useState(0);
  const [bootstrapError, setBootstrapError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isThreadBootstrapping, setIsThreadBootstrapping] = useState(true);
  const [isLoadingOlderMessages, setIsLoadingOlderMessages] = useState(false);
  const [nextMessageCursor, setNextMessageCursor] = useState<string | null>(null);
  const [threadId, setThreadId] = useState<string | null>(null);
  const initializingThreadRef = useRef(false);
  const loadingOlderMessagesRef = useRef(false);

  const consumeRun = useCallback(async (runId: string, resolvedThreadId: string) => {
    setActiveRunId(runId);
    const result = await followRun(runId, resolvedThreadId);
    dispatch({ type: "schedule_changed" });
    dispatch({ type: "run_result_received", runId, text: result });
  }, [dispatch, followRun]);

  useEffect(() => {
    if (initializingThreadRef.current) return;
    initializingThreadRef.current = true;
    setBootstrapError(null);
    setIsThreadBootstrapping(true);

    async function initializeThread() {
      const currentThread = await getPrimaryConversation();
      const resolvedThreadId = currentThread.id;

      const history = await getThreadMessages(resolvedThreadId);
      setThreadId(resolvedThreadId);
      setNextMessageCursor(history.next_cursor);
      dispatch({
        type: "messages_replaced",
        messages: history.items.length
          ? history.items.map((message) => persistedMessage(message, locale))
          : initialMessages(locale),
      });

      const activeRun = await getActiveRun(resolvedThreadId);
      if (!activeRun) return;
      setIsSubmitting(true);
      dispatch({ type: "progress_reset" });
      try {
        await consumeRun(activeRun.id, resolvedThreadId);
      } finally {
        setIsSubmitting(false);
        setActiveRunId(null);
      }
    }

    void initializeThread()
      .catch((error: unknown) => {
        initializingThreadRef.current = false;
        setBootstrapError(userFacingApiError(error, t("chat.bootstrapFailed"), locale));
      })
      .finally(() => setIsThreadBootstrapping(false));
  }, [bootstrapAttempt, consumeRun, dispatch, locale, t]);

  const submitCommand = useCallback(async (submittedText: string) => {
    const text = submittedText.trim();
    if (!text || isSubmitting || !threadId) return;

    setIsSubmitting(true);
    dispatch({ type: "progress_reset" });
    dispatch({ type: "message_appended", message: createMessage("user", text, undefined, undefined, locale) });
    try {
      const command = await createCommandRun(threadId, { message: text });
      await consumeRun(command.run_id, threadId);
    } catch (error) {
      dispatch({ type: "activity_failed" });
      dispatch({
        type: "message_appended",
        message: createMessage(
          "assistant",
          userFacingApiError(error, t("chat.requestFailed"), locale),
          undefined,
          undefined,
          locale,
        ),
      });
    } finally {
      setIsSubmitting(false);
      setActiveRunId(null);
    }
  }, [consumeRun, dispatch, isSubmitting, locale, t, threadId]);

  const cancelActiveRun = useCallback(async () => {
    if (!activeRunId) return;
    try {
      await cancelRun(activeRunId);
    } catch (error) {
      dispatch({
        type: "message_appended",
        message: createMessage(
          "assistant",
          userFacingApiError(error, t("chat.stopFailed"), locale),
          undefined,
          undefined,
          locale,
        ),
      });
    }
  }, [activeRunId, dispatch, locale, t]);

  const markScheduleChanged = useCallback(() => {
    dispatch({ type: "schedule_changed" });
  }, [dispatch]);

  const loadOlderMessages = useCallback(async () => {
    if (!threadId || !nextMessageCursor || loadingOlderMessagesRef.current) return;
    loadingOlderMessagesRef.current = true;
    setIsLoadingOlderMessages(true);
    try {
      const history = await getThreadMessages(threadId, nextMessageCursor);
      setNextMessageCursor(history.next_cursor);
      dispatch({
        type: "messages_prepended",
          messages: history.items.map((message) => persistedMessage(message, locale)),
      });
    } finally {
      loadingOlderMessagesRef.current = false;
      setIsLoadingOlderMessages(false);
    }
  }, [dispatch, locale, nextMessageCursor, threadId]);

  const retryBootstrap = useCallback(() => {
    setBootstrapAttempt((current) => current + 1);
  }, []);

  return {
    activeRunId,
    activityRunId,
    activityState,
    bootstrapError,
    cancelActiveRun,
    isSubmitting,
    isThreadBootstrapping,
    isLoadingOlderMessages,
    hasOlderMessages: nextMessageCursor !== null,
    loadOlderMessages,
    markScheduleChanged,
    messages,
    progress,
    retryBootstrap,
    scheduleRevision,
    submitCommand,
    threadId,
  };
}
