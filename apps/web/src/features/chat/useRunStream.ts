"use client";

import { useCallback, useEffect, useMemo, useReducer, useRef } from "react";
import { EventSource } from "eventsource";
import { getMessage, useI18n } from "@/i18n";
import { apiErrorFromResponse } from "@/lib/api/client";
import { sessionAuthorization } from "@/lib/api/sessionToken";
import { getRun, getThreadMessages } from "./api";
import { initialMessages } from "./conversationMessages";
import { isTerminalRunEvent, parseRunEvent, runEventNames, type RunEvent } from "./runEvents";
import { runStreamReducer, terminalFallback, terminalEventFromRun, terminalStatuses } from "./runStreamState";

export function useRunStream(apiUrl: string) {
  const { locale } = useI18n();
  const [state, dispatch] = useReducer(runStreamReducer, {
    activityRunId: null,
    activityState: "idle",
    messages: initialMessages(locale),
    progress: [],
    scheduleRevision: 0,
  });
  const activeStreamRef = useRef<EventSource | null>(null);

  useEffect(() => () => activeStreamRef.current?.close(), []);

  const followRun = useCallback((runId: string, threadId: string): Promise<string> => {
    const authorization = sessionAuthorization();
    return new Promise((resolve, reject) => {
      let retries = 0;
      let settled = false;
      let terminalReconnectAttempted = false;
      let replayIncomplete = false;

      function finish(stream: EventSource, text: string) {
        if (settled) return;
        settled = true;
        stream.close();
        activeStreamRef.current = null;
        resolve(text);
      }

      function fail(stream: EventSource, error: unknown) {
        if (settled) return;
        settled = true;
        stream.close();
        activeStreamRef.current = null;
        reject(error);
      }

      function recoverConversation() {
        replayIncomplete = true;
        void getThreadMessages(threadId)
          .then((history) => {
            if (settled) return;
            const message = history.items.find(
              (candidate) => candidate.role === "assistant" && candidate.run_id === runId,
            );
            if (message) dispatch({ type: "stream_replayed", runId, message });
          })
          .catch(() => undefined);
      }

      function connect() {
        const stream = new EventSource(`${apiUrl}/api/runs/${runId}/events/stream`, {
          async fetch(input, init) {
            const headers = new Headers(init?.headers);
            if (authorization) headers.set("Authorization", authorization);
            const response = await fetch(input, { ...init, headers, credentials: "omit" });
            if (response.status === 401 && !settled) {
              fail(stream, await apiErrorFromResponse(response, authorization));
            }
            return response;
          },
        });
        activeStreamRef.current = stream;
        stream.onopen = () => { retries = 0; };

        const handleEvent = (rawEvent: Event) => {
          let event: RunEvent;
          try {
            event = parseRunEvent(rawEvent.type, (rawEvent as MessageEvent<string>).data, locale);
          } catch (error) {
            fail(stream, error);
            return;
          }
          if (event.type === "replay_gap") {
            recoverConversation();
            return;
          }
          if (event.type !== "assistant_delta" || !replayIncomplete) {
            dispatch({ type: "run_event", event, runId });
          }
          if (isTerminalRunEvent(event)) finish(stream, event.content ?? terminalFallback(event, locale));
        };

        for (const eventName of runEventNames) stream.addEventListener(eventName, handleEvent);

        stream.onerror = () => {
          if (settled) return;
          void getRun(runId)
            .then((run) => {
              if (terminalStatuses.has(run.status)) {
                if (!terminalReconnectAttempted) {
                  terminalReconnectAttempted = true;
                  stream.close();
                  connect();
                  return;
                }
                const terminalEvent = terminalEventFromRun(run.status, run.last_ai_message);
                if (terminalEvent === null) return;
                dispatch({
                  type: "run_event",
                  runId,
                  event: terminalEvent,
                });
                finish(stream, run.last_ai_message ?? getMessage(locale, "chat.ended"));
                return;
              }
              retries += 1;
              if (retries > 4) fail(stream, new Error("Run event stream disconnected"));
            })
            .catch((error: unknown) => fail(stream, error));
        };
      }

      connect();
    });
  }, [apiUrl, dispatch, locale]);

  return useMemo(() => ({ state, dispatch, followRun }), [followRun, state]);
}
