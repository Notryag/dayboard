"use client";

import { useI18n } from "@/i18n";
import styles from "./ConversationSuggestions.module.css";

const SUGGESTION_KEYS = ["chat.suggestionCreate", "chat.suggestionTask", "chat.suggestionQuery"] as const;

type ConversationSuggestionsProps = {
  onSelect: (text: string) => void;
};

export function ConversationSuggestions({ onSelect }: ConversationSuggestionsProps) {
  const { t } = useI18n();
  return (
    <div aria-label={t("chat.suggestionsLabel")} className={styles.suggestions} role="group">
      {SUGGESTION_KEYS.map((key) => (
        <button className={styles.suggestion} key={key} onClick={() => onSelect(t(key))} type="button">
          {t(key)}
        </button>
      ))}
    </div>
  );
}
