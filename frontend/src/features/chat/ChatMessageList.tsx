"use client";

import {
  type CSSProperties,
  type MouseEvent as ReactMouseEvent,
  type PointerEvent as ReactPointerEvent,
  type RefObject,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { Copy, ScanText, Sparkles } from "lucide-react";
import Markdown from "react-markdown";
import { useI18n } from "@/i18n";
import { ChoiceOptions } from "@/features/clarifications/ChoiceOptions";
import { ClarificationInteraction } from "@/features/clarifications/ClarificationInteraction";
import {
  clarificationPresentation,
  type ConversationState,
} from "@/features/clarifications/types";
import { ScheduleItem } from "@/features/schedule/ScheduleItem";
import type { ScheduleChange, ScheduleResultPart } from "@/features/schedule/types";
import styles from "./ChatMessageList.module.css";

export type ChatMessage = {
  id: string;
  role: "assistant" | "user";
  text: string;
  time: string;
  runId?: string;
  parts?: ScheduleResultPart[];
  suggestions?: string[];
};

type ChatMessageListProps = {
  conversationState: ConversationState | null;
  isSubmitting: boolean;
  hasOlderMessages: boolean;
  isLoadingOlderMessages: boolean;
  messages: ChatMessage[];
  onLoadOlderMessages: () => void;
  onChanged: (change?: ScheduleChange) => void;
  onClarificationChoice: (optionKey: string) => void;
  onSuggestion: (text: string) => void;
  scrollRef: RefObject<HTMLElement | null>;
  timezone: string;
};

type MessageActionMenu = {
  messageId: string;
  placement: "above" | "below";
  text: string;
  x: number;
  y: number;
};

const longPressDurationMs = 450;
const longPressMoveTolerancePx = 10;

function messageTextId(messageId: string) {
  return `chat-message-text-${messageId}`;
}

export function ChatMessageList({
  conversationState,
  hasOlderMessages,
  isLoadingOlderMessages,
  isSubmitting,
  messages,
  onChanged,
  onClarificationChoice,
  onSuggestion,
  onLoadOlderMessages,
  scrollRef,
  timezone,
}: ChatMessageListProps) {
  const { t } = useI18n();
  const [messageMenu, setMessageMenu] = useState<MessageActionMenu | null>(null);
  const pressOriginRef = useRef<{ x: number; y: number } | null>(null);
  const pressTimerRef = useRef<number | null>(null);
  const previousLayoutRef = useRef<{ firstMessageId: string | undefined; height: number } | null>(null);
  const activeClarification = clarificationPresentation(conversationState);

  useLayoutEffect(() => {
    const container = scrollRef.current;
    if (!container) return;
    const firstMessageId = messages[0]?.id;
    const previous = previousLayoutRef.current;
    if (
      previous
      && previous.firstMessageId !== firstMessageId
      && messages.some((message) => message.id === previous.firstMessageId)
    ) {
      container.scrollTop += container.scrollHeight - previous.height;
    }
    previousLayoutRef.current = { firstMessageId, height: container.scrollHeight };
  }, [messages, scrollRef]);

  function handleScroll() {
    const container = scrollRef.current;
    if (
      container
      && container.scrollTop <= 80
      && hasOlderMessages
      && !isLoadingOlderMessages
    ) {
      onLoadOlderMessages();
    }
  }

  function clearLongPress() {
    if (pressTimerRef.current !== null) {
      window.clearTimeout(pressTimerRef.current);
      pressTimerRef.current = null;
    }
    pressOriginRef.current = null;
  }

  function openMessageMenu(message: ChatMessage, element: HTMLElement) {
    const rect = element.getBoundingClientRect();
    const placement = rect.top > 72 ? "above" : "below";
    const renderedText = document.getElementById(messageTextId(message.id))?.innerText;
    setMessageMenu({
      messageId: message.id,
      placement,
      text: renderedText || message.text,
      x: rect.left + rect.width / 2,
      y: placement === "above" ? rect.top : rect.bottom,
    });
  }

  function handlePointerDown(
    event: ReactPointerEvent<HTMLElement>,
    message: ChatMessage,
  ) {
    if (event.pointerType === "mouse" || event.button !== 0) return;
    if ((event.target as HTMLElement).closest("button, a, input, textarea, select")) return;

    clearLongPress();
    pressOriginRef.current = { x: event.clientX, y: event.clientY };
    const element = event.currentTarget;
    pressTimerRef.current = window.setTimeout(() => {
      pressTimerRef.current = null;
      pressOriginRef.current = null;
      navigator.vibrate?.(8);
      openMessageMenu(message, element);
    }, longPressDurationMs);
  }

  function handlePointerMove(event: ReactPointerEvent<HTMLElement>) {
    const origin = pressOriginRef.current;
    if (!origin) return;
    if (
      Math.abs(event.clientX - origin.x) > longPressMoveTolerancePx ||
      Math.abs(event.clientY - origin.y) > longPressMoveTolerancePx
    ) {
      clearLongPress();
    }
  }

  function handleContextMenu(
    event: ReactMouseEvent<HTMLElement>,
    message: ChatMessage,
  ) {
    if ((event.target as HTMLElement).closest("button, a, input, textarea, select")) return;
    event.preventDefault();
    clearLongPress();
    openMessageMenu(message, event.currentTarget);
  }

  async function copyMessageText() {
    if (!messageMenu) return;
    try {
      await navigator.clipboard.writeText(messageMenu.text);
    } catch {
      const textarea = document.createElement("textarea");
      textarea.value = messageMenu.text;
      textarea.setAttribute("readonly", "");
      textarea.style.position = "fixed";
      textarea.style.opacity = "0";
      document.body.appendChild(textarea);
      textarea.select();
      document.execCommand("copy");
      textarea.remove();
    }
    setMessageMenu(null);
  }

  function selectMessageText() {
    if (!messageMenu) return;
    const selectedMessageId = messageMenu.messageId;
    setMessageMenu(null);
    window.requestAnimationFrame(() => {
      const textElement = document.getElementById(messageTextId(selectedMessageId));
      const selection = window.getSelection();
      if (!textElement || !selection) return;
      const range = document.createRange();
      range.selectNodeContents(textElement);
      selection.removeAllRanges();
      selection.addRange(range);
    });
  }

  useEffect(() => {
    return () => {
      if (pressTimerRef.current !== null) window.clearTimeout(pressTimerRef.current);
    };
  }, []);

  useEffect(() => {
    if (!messageMenu) return;
    function closeOnEscape(event: KeyboardEvent) {
      if (event.key === "Escape") setMessageMenu(null);
    }
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [messageMenu]);

  return (
    <>
      <section
        aria-label={t("chat.conversationHistory")}
        aria-busy={isLoadingOlderMessages}
        className={styles.messages}
        onScroll={handleScroll}
        ref={scrollRef}
      >
        {messages.map((message) => {
          const isUser = message.role === "user";
          const scheduleItems = isUser ? [] : (message.parts ?? []).map((part) => part.item);
          const suggestions = message === messages.at(-1) && !isUser ? message.suggestions : undefined;
          const messageArticle = (
            <article
              className={`${styles.message} ${
                isUser ? styles.userMessage : styles.assistantMessage
              }`}
              onContextMenu={(event) => handleContextMenu(event, message)}
              onPointerCancel={clearLongPress}
              onPointerDown={(event) => handlePointerDown(event, message)}
              onPointerLeave={clearLongPress}
              onPointerMove={handlePointerMove}
              onPointerUp={clearLongPress}
            >
              {isUser ? (
                <p id={messageTextId(message.id)}>{message.text}</p>
              ) : (
                <div className={styles.messageText} id={messageTextId(message.id)}>
                  <Markdown>{message.text}</Markdown>
                </div>
              )}
              {suggestions?.length ? (
                <ChoiceOptions
                  disabled={isSubmitting}
                  options={suggestions.map((label, index) => ({ key: String(index), label }))}
                  onSelect={(index) => onSuggestion(suggestions[Number(index)])}
                />
              ) : null}
              {conversationState &&
              !isUser &&
              message.runId === conversationState.interaction.source_run_id &&
              activeClarification ? (
                <ClarificationInteraction
                  disabled={isSubmitting}
                  interaction={activeClarification}
                  onSelect={onClarificationChoice}
                />
              ) : null}
              {message.time ? <time>{message.time}</time> : null}
            </article>
          );
          return (
            <div
              className={`${styles.messageRow} ${isUser ? styles.userRow : styles.assistantRow}`}
              key={message.id}
            >
              {!isUser ? (
                <span aria-hidden="true" className={styles.assistantMark}>
                  <Sparkles size={15} strokeWidth={2.2} />
                </span>
              ) : null}
              {isUser ? messageArticle : (
                <div className={styles.assistantContent}>
                  {scheduleItems.length ? (
                    <div aria-label={t("chat.scheduleResult")} className={styles.scheduleResults}>
                      {scheduleItems.map((item) => (
                      <ScheduleItem
                        item={item}
                        key={`${item.kind}-${item.value.id}`}
                        onChanged={onChanged}
                        timezone={timezone}
                        variant="chat"
                      />
                      ))}
                    </div>
                  ) : null}
                  {message.text ? messageArticle : null}
                </div>
              )}
            </div>
          );
        })}
      </section>

      {messageMenu
        ? createPortal(
            <div
              className={styles.messageMenuLayer}
              onPointerDown={(event) => {
                if (event.target === event.currentTarget) setMessageMenu(null);
              }}
              role="presentation"
            >
              <div
                aria-label={t("chat.messageActions")}
                className={`${styles.messageMenu} ${
                  messageMenu.placement === "above"
                    ? styles.messageMenuAbove
                    : styles.messageMenuBelow
                }`}
                role="menu"
                style={
                  {
                    "--chat-menu-anchor-x": `${messageMenu.x}px`,
                    "--chat-menu-anchor-y": `${messageMenu.y}px`,
                  } as CSSProperties
                }
              >
                <button onClick={() => void copyMessageText()} role="menuitem" type="button">
                  <Copy aria-hidden="true" size={18} />
                  <span>{t("chat.copy")}</span>
                </button>
                <button onClick={selectMessageText} role="menuitem" type="button">
                  <ScanText aria-hidden="true" size={18} />
                  <span>{t("chat.selectText")}</span>
                </button>
              </div>
            </div>,
            document.body,
          )
        : null}
    </>
  );
}
