"use client";

import { Fragment, useEffect, useMemo, useState } from "react";
import { ChevronDown, Clock3, LoaderCircle, RotateCw } from "lucide-react";
import { useI18n } from "@/i18n";
import { dateKeyInTimezone, formatScheduleTime } from "./date";
import { ScheduleItem } from "./ScheduleItem";
import type { CalendarEntry, ScheduleChange, TaskItem } from "./types";
import type { SchedulePageResource } from "./useSchedulePage";
import type { ReminderFocusTarget } from "@/features/reminders/types";
import styles from "./schedule.module.css";

type DayAgendaSectionProps = {
  calendar: SchedulePageResource<CalendarEntry>;
  focusTarget: ReminderFocusTarget | null;
  onChanged: (change?: ScheduleChange) => void;
  selectedDate: string;
  tasks: SchedulePageResource<TaskItem>;
  timezone: string;
};

type AgendaItem =
  | { entry: CalendarEntry; id: string; kind: "calendar"; label: string; sortKey: string }
  | { id: string; kind: "task"; label: string; sortKey: string; task: TaskItem };

const NOW_REFRESH_MS = 60_000;

function useNow() {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), NOW_REFRESH_MS);
    return () => window.clearInterval(timer);
  }, []);
  return now;
}

function isPastCalendarEntry(item: AgendaItem, now: number) {
  if (item.kind !== "calendar" || !item.entry.end_time) return false;
  return Date.parse(item.entry.end_time) <= now;
}

function RetryNotice({ message, onRetry }: { message: string; onRetry: () => void }) {
  const { t } = useI18n();
  return (
    <div className={styles.sourceError} role="status">
      <span>{message}</span>
      <button aria-label={t("common.retry")} onClick={onRetry} title={t("common.retry")} type="button">
        <RotateCw size={15} />
      </button>
    </div>
  );
}

export function DayAgendaSection({
  calendar,
  focusTarget,
  onChanged,
  selectedDate,
  tasks,
  timezone,
}: DayAgendaSectionProps) {
  const { locale, t } = useI18n();
  const now = useNow();
  const items = useMemo<AgendaItem[]>(() => {
    const calendarItems: AgendaItem[] = calendar.items.map((entry) => ({
      entry,
      id: `calendar-${entry.id}`,
      kind: "calendar",
      label: entry.start_time ? formatScheduleTime(entry.start_time, timezone, locale) : t("schedule.anytime"),
      sortKey: entry.start_time ?? `${entry.scheduled_date}T00:00:00`,
    }));
    const taskItems: AgendaItem[] = tasks.items.flatMap((task) =>
      task.due_at
        ? [{ id: `task-${task.id}`, kind: "task" as const, label: formatScheduleTime(task.due_at, timezone, locale), sortKey: task.due_at, task }]
        : [],
    );
    return [...calendarItems, ...taskItems].sort((left, right) => {
      const timeDifference = Date.parse(left.sortKey) - Date.parse(right.sortKey);
      if (timeDifference !== 0) return timeDifference;
      return left.kind.localeCompare(right.kind);
    });
  }, [calendar.items, locale, t, tasks.items, timezone]);

  const loadingWithoutItems = !items.length && (calendar.loading || tasks.loading);
  const hasErrors = Boolean(calendar.error || tasks.error);
  const hasMore = Boolean(calendar.cursor || tasks.cursor);
  const nowDate = new Date(now);
  const showNow = selectedDate === dateKeyInTimezone(nowDate, timezone) &&
    (items.length > 0 || (!loadingWithoutItems && !hasErrors));
  const nextTimedIndex = showNow ? items.findIndex((item) => {
    const time = item.kind === "calendar" ? item.entry.start_time : item.task.due_at;
    return time !== null && Date.parse(time) > now;
  }) : -1;
  const markerIndex = nextTimedIndex === -1 ? items.length : nextTimedIndex;
  const nowMarker = showNow ? (
    <li aria-hidden="true" className={styles.nowMarker}>
      <time>{formatScheduleTime(nowDate.toISOString(), timezone, locale)}</time>
      <span>{t("schedule.now")}</span>
    </li>
  ) : null;

  return (
    <section
      aria-busy={calendar.loading || tasks.loading}
      aria-labelledby="day-agenda-heading"
      className={styles.section}
    >
      <div className={styles.sectionHeader}>
        <div className={`${styles.sectionTitle} ${styles.agendaSectionTitle}`}>
          <Clock3 aria-hidden="true" size={18} />
          <h3 id="day-agenda-heading">{t("schedule.dayAgenda")}</h3>
        </div>
        {!loadingWithoutItems && !hasErrors ? (
          <span>{t("common.items", { count: `${items.length}${hasMore ? "+" : ""}` })}</span>
        ) : null}
      </div>

      {loadingWithoutItems ? (
        <div className={styles.notice} role="status">
          <LoaderCircle className={styles.spinner} size={20} />
          <p>{t("schedule.loadingAgenda")}</p>
        </div>
      ) : null}

      {items.length || nowMarker ? (
        <ol className={styles.agendaList}>
          {items.map((item, index) => {
            const past = isPastCalendarEntry(item, now);
            return (
              <Fragment key={item.id}>
                {index === markerIndex ? nowMarker : null}
                <li className={past ? styles.pastAgendaRow : undefined}>
                  <time dateTime={item.sortKey}>{item.label}</time>
                  <ScheduleItem
                    highlighted={
                      focusTarget?.sourceId === (item.kind === "calendar" ? item.entry.id : item.task.id)
                    }
                    item={
                      item.kind === "calendar"
                        ? { kind: "calendar", value: item.entry }
                        : { kind: "task", value: item.task }
                    }
                    onChanged={onChanged}
                    past={past}
                    timezone={timezone}
                    variant="agenda"
                  />
                </li>
              </Fragment>
            );
          })}
          {markerIndex === items.length ? nowMarker : null}
        </ol>
      ) : null}

      {!loadingWithoutItems && !items.length && !hasErrors ? (
        <p className={styles.empty}>{t("schedule.todayEmpty")}</p>
      ) : null}

      {calendar.error ? <RetryNotice message={calendar.error} onRetry={calendar.retry} /> : null}
      {tasks.error ? <RetryNotice message={tasks.error} onRetry={tasks.retry} /> : null}

      {calendar.cursor ? (
        <button
          className={styles.moreButton}
          disabled={calendar.loading}
          onClick={calendar.loadMore}
          type="button"
        >
          {calendar.loading ? (
            <LoaderCircle className={styles.spinner} size={16} />
          ) : (
            <ChevronDown size={16} />
          )}
          {calendar.loading ? t("common.loading") : t("schedule.moreSchedule")}
        </button>
      ) : null}
      {tasks.cursor ? (
        <button
          className={styles.moreButton}
          disabled={tasks.loading}
          onClick={tasks.loadMore}
          type="button"
        >
          {tasks.loading ? (
            <LoaderCircle className={styles.spinner} size={16} />
          ) : (
            <ChevronDown size={16} />
          )}
          {tasks.loading ? t("common.loading") : t("schedule.moreTasks")}
        </button>
      ) : null}
    </section>
  );
}
