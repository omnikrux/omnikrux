// "task call bank fri": the words after `task`, split into a title and an optional date.
// The date reader is the Calendar picker's own, loaded only when somebody types `task `.
import type * as When from "../../design/when";

export type WhenReader = typeof When;
export const TASK_WORDS = /^\s*task\s+(\S[\s\S]*)$/i;
export const TASK_TITLE_MAX = 200; // what the task form allows
export const TASK_EXAMPLE = "task call bank fri";
export const loadWhen = (): Promise<WhenReader> => import("../../design/when");

export interface QuickTask { title: string; due: string | null; label: string }

/**
 * The last four, three, two, then one word are tried as a date, and only a whole tail counts; the title keeps at
 * least one word. Without the reader (it did not load) every word is the title. `now` is the person's own wall clock, so `fri` is the Friday of their own day.
 */
export function readTask(text: string, now: Date, when: WhenReader | null, keepWords = false): QuickTask | null {
  const words = TASK_WORDS.exec(text)?.[1].trim().split(/\s+/);
  if (!words) return null;
  if (!when || keepWords) return { title: words.join(" ").slice(0, TASK_TITLE_MAX), due: null, label: "No date" };
  const wall = when.wall(now.getFullYear(), now.getMonth() + 1, now.getDate(), now.getHours(), now.getMinutes());
  for (let n = Math.min(4, words.length - 1); n > 0; n--) {
    if (n === 1 && /^\d+\.\d+$/.test(words[words.length - 1])) continue; // a version number, not 11 March
    const day = when.parseWhen(words.slice(-n).join(" "), wall, wall, "date");
    if (day) {
      let d = when.startOfDay(day);
      // A day with no year that has passed is the next one's: typed in December, `3 jan` is next month.
      if (d < when.startOfDay(wall) && !/\b\d{4}\b/.test(words.slice(-n).join(" "))) d = when.wall(d.getUTCFullYear() + 1, d.getUTCMonth() + 1, d.getUTCDate());
      return { title: words.slice(0, -n).join(" ").slice(0, TASK_TITLE_MAX), due: when.dayValue(d),
        label: `${when.DAY_NAMES[d.getUTCDay()]} ${d.getUTCDate()} ${when.MONTH_NAMES[d.getUTCMonth()]}${d.getUTCFullYear() === now.getFullYear() ? "" : ` ${d.getUTCFullYear()}`}` };
    }
  }
  return { title: words.join(" ").slice(0, TASK_TITLE_MAX), due: null, label: "No date" };
}
