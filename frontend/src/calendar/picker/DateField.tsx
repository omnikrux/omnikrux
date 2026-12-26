import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { zonedParts } from "../time";
import styles from "./Picker.module.css";
import { DAY_NAMES, MONTH_NAMES, addDays, addMinutes, clockValue, label, lengthText, parseWhen, readValue, sameDay, startOfDay, wall, writeValue, type Mode, type Wall } from "../../design/when";

type Props = {
  id: string;
  mode: Mode;
  /** "YYYY-MM-DD", "YYYY-MM-DDTHH:mm" or "HH:mm", wall time in `zone`. "" means none. */
  value: string;
  onChange: (value: string) => void;
  zone: string;
  disabled?: boolean;
  /** On the end field of a range: the start, so the length between the two shows under the field. */
  partner?: string;
  "aria-invalid"?: boolean;
  "aria-describedby"?: string;
};

const SLOTS = Array.from({ length: 48 }, (_, i) => `${String(Math.floor(i / 2)).padStart(2, "0")}:${i % 2 ? "30" : "00"}`);
const monthStart = (w: Wall) => wall(w.getUTCFullYear(), w.getUTCMonth() + 1, 1);

export function DateField({ id, mode, value, onChange, zone, disabled, partner, "aria-invalid": invalid, "aria-describedby": describedBy }: Props) {
  const uid = useId();
  const nowWall = () => { const p = zonedParts(new Date(), zone); return wall(p.y, p.m, p.d, p.h, p.min); };
  const current = readValue(value);
  const [open, setOpen] = useState(false);
  const [text, setText] = useState<string | null>(null); // what is being typed; null shows the value
  const [bad, setBad] = useState(false);
  const [focusDay, setFocusDay] = useState<Wall>(() => startOfDay(current ?? nowWall()));
  const root = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const grid = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const timeBox = useRef<HTMLInputElement>(null);
  const [live, setLive] = useState("");
  const [timeText, setTimeText] = useState<string | null>(null);

  const shown = text ?? (current ? label(current, mode) : "");
  const set = (w: Wall) => { onChange(writeValue(w, mode)); setText(null); setBad(false); };
  const withDay = (d: Wall): Wall => mode === "date" ? d : wall(d.getUTCFullYear(), d.getUTCMonth() + 1, d.getUTCDate(), current?.getUTCHours() ?? 9, current?.getUTCMinutes() ?? 0);
  const close = (focus: boolean) => { setOpen(false); if (focus) input.current?.focus(); };

  useEffect(() => {
    if (!open) return;
    const away = (e: PointerEvent) => { if (!root.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("pointerdown", away);
    return () => document.removeEventListener("pointerdown", away);
  }, [open]);
  useEffect(() => { if (open) list.current?.querySelector<HTMLElement>('[aria-selected="true"]')?.scrollIntoView?.({ block: "center" }); }, [open, value]);
  const justOpened = useRef(false);
  useEffect(() => {
    // Follow the focused day only while the keyboard is in the grid (or it just opened), never pull focus from the time box.
    const g = grid.current;
    if (open && g && (justOpened.current || g.contains(document.activeElement))) g.querySelector<HTMLElement>('[tabindex="0"]')?.focus({ preventScroll: true });
    justOpened.current = false;
  }, [open, focusDay]);

  function openPicker() { if (disabled) return; setFocusDay(startOfDay(current ?? nowWall())); justOpened.current = true; setOpen(true); }
  function commitText() {
    if (text === null) return;
    if (text.trim() === "") { onChange(""); setText(null); setBad(false); return; }
    // "+2h" in an end field counts from the start, not from now.
    const from = partner && text.trim().startsWith("+") ? readValue(partner) : null;
    const w = parseWhen(text, current ?? nowWall(), from ?? nowWall(), mode);
    if (!w) { setBad(true); return; }
    set(w);
    setFocusDay(startOfDay(w));
  }
  function typed(e: KeyboardEvent) {
    if (e.key === "Enter") { e.preventDefault(); commitText(); }
    else if (e.key === "ArrowDown" || (e.altKey && e.key === "ArrowDown")) { e.preventDefault(); openPicker(); }
    else if (e.key === "Escape" && open) { e.stopPropagation(); close(false); }
  }
  function gridKey(e: KeyboardEvent) {
    const move = (d: Wall) => { e.preventDefault(); setFocusDay(d); };
    const y = focusDay.getUTCFullYear(), m = focusDay.getUTCMonth() + 1, d = focusDay.getUTCDate();
    const clampMonth = (n: number) => { const t = wall(y, m + n, 1); const last = wall(t.getUTCFullYear(), t.getUTCMonth() + 2, 0).getUTCDate(); return wall(t.getUTCFullYear(), t.getUTCMonth() + 1, Math.min(d, last)); };
    switch (e.key) {
      case "ArrowLeft": return move(addDays(focusDay, -1));
      case "ArrowRight": return move(addDays(focusDay, 1));
      case "ArrowUp": return move(addDays(focusDay, -7));
      case "ArrowDown": return move(addDays(focusDay, 7));
      case "PageUp": return move(clampMonth(e.shiftKey ? -12 : -1));
      case "PageDown": return move(clampMonth(e.shiftKey ? 12 : 1));
      case "Home": return move(addDays(focusDay, -((focusDay.getUTCDay() + 6) % 7)));
      case "End": return move(addDays(focusDay, 6 - ((focusDay.getUTCDay() + 6) % 7)));
      case "Enter": case " ": e.preventDefault(); pickDay(focusDay); return;
      case "Escape": e.preventDefault(); e.stopPropagation(); close(true); return;
    }
  }
  function pickDay(d: Wall) {
    const w = withDay(d);
    set(w);
    setLive(`${label(w, mode)} chosen`);
    if (mode === "date") close(true); else timeBox.current?.focus();
  }
  function pickTime(slot: string) {
    const [h, mi] = slot.split(":").map(Number);
    const base = current ?? withDay(focusDay);
    const w = mode === "time" ? wall(1970, 1, 1, h, mi) : wall(base.getUTCFullYear(), base.getUTCMonth() + 1, base.getUTCDate(), h, mi);
    set(w);
    setLive(`${slot} chosen`);
  }
  function step(n: number) {
    const base = current ?? withDay(focusDay);
    const w = addMinutes(base, n);
    set(mode === "time" ? wall(1970, 1, 1, w.getUTCHours(), w.getUTCMinutes()) : w);
    setFocusDay(startOfDay(w));
  }
  function commitTime() {
    if (timeText === null) return;
    const w = parseWhen(timeText, current ?? nowWall(), nowWall(), "time");
    if (w) pickTime(clockValue(w));
    setTimeText(null);
  }

  const first = monthStart(focusDay);
  const lead = (first.getUTCDay() + 6) % 7;
  const cells = Array.from({ length: 42 }, (_, i) => addDays(first, i - lead));
  const today = startOfDay(nowWall());
  const tmr = addDays(today, 1);
  const eg = `${tmr.getUTCDate()} ${MONTH_NAMES[tmr.getUTCMonth()].slice(0, 3)}`; // tomorrow, so the example is never a past day
  const monthLabel = `${MONTH_NAMES[first.getUTCMonth()]} ${first.getUTCFullYear()}`;
  const len = partner && current ? lengthText(partner, value) : null;
  const reversed = !!(partner && current && readValue(partner) && !len);
  const hasTime = mode !== "date";

  return (
    <div className={styles.field} ref={root} data-open={open}>
      <div className={styles.box} data-invalid={invalid || bad || undefined}>
        <input data-unread={bad || undefined}
          id={id} ref={input} className={styles.text} role="combobox" aria-haspopup="dialog" aria-expanded={open} aria-controls={`${uid}-pop`}
          aria-invalid={invalid || bad || undefined} aria-describedby={[describedBy, bad ? `${uid}-bad` : ""].filter(Boolean).join(" ") || undefined}
          autoComplete="off" disabled={disabled} value={shown} placeholder={mode === "time" ? "9:00" : mode === "date" ? `${eg}, tomorrow` : `${eg} 09:00, tomorrow 9, +2h`}
          onChange={e => { setText(e.target.value); setBad(false); }} onFocus={e => e.currentTarget.select()} onBlur={commitText} onKeyDown={typed}
        />
        <button type="button" data-keep className={styles.toggle} disabled={disabled} aria-label={`Choose ${mode === "time" ? "time" : mode === "date" ? "date" : "date and time"}`} aria-expanded={open}
          onClick={() => (open ? close(true) : openPicker())}>
          <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><rect x="2" y="3" width="12" height="11" rx="2.5" fill="none" stroke="currentColor" strokeWidth="1.4" /><path d="M2 6.5h12M5.5 1.8v2.6M10.5 1.8v2.6" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" /></svg>
        </button>
      </div>
      {bad && <p id={`${uid}-bad`} className={styles.bad} role="alert">Not a date I can read. Try {eg} 09:00, tomorrow 9 or +2h.</p>}
      {len && <span className={styles.len} aria-label={`Length ${len}`}>{len}</span>}
      {reversed && <span className={styles.len} data-bad="true">Ends before it starts</span>}
      {open && (
        <div id={`${uid}-pop`} className={styles.pop} role="dialog" onKeyDown={e => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(true); } }} aria-label={mode === "time" ? "Choose a time" : "Choose a date and time"} data-mode={mode}>
          {mode !== "time" && (
            <div className={styles.cal}>
              <div className={styles.calHead}>
                <button type="button" data-keep className={styles.nav} aria-label="Previous month" onClick={() => setFocusDay(wall(first.getUTCFullYear(), first.getUTCMonth(), 1))}>‹</button>
                <b id={`${uid}-month`} aria-live="polite">{monthLabel}</b>
                <button type="button" data-keep className={styles.nav} aria-label="Next month" onClick={() => setFocusDay(wall(first.getUTCFullYear(), first.getUTCMonth() + 2, 1))}>›</button>
              </div>
              <div role="grid" aria-labelledby={`${uid}-month`} ref={grid} onKeyDown={gridKey}>
                <div role="row" className={styles.week}>{[1, 2, 3, 4, 5, 6, 0].map(n => <span key={n} role="columnheader" aria-label={DAY_NAMES[n]}>{DAY_NAMES[n].slice(0, 2)}</span>)}</div>
                {Array.from({ length: 6 }, (_, r) => (
                  <div role="row" className={styles.week} key={r}>
                    {cells.slice(r * 7, r * 7 + 7).map(c => {
                      const sel = !!current && sameDay(c, current);
                      const out = c.getUTCMonth() !== first.getUTCMonth();
                      return (
                        <button key={c.getTime()} type="button" role="gridcell" className={styles.day} tabIndex={sameDay(c, focusDay) ? 0 : -1}
                          aria-selected={sel} aria-current={sameDay(c, today) ? "date" : undefined} data-out={out || undefined} data-today={sameDay(c, today) || undefined}
                          aria-label={`${DAY_NAMES[c.getUTCDay()]} ${c.getUTCDate()} ${MONTH_NAMES[c.getUTCMonth()]} ${c.getUTCFullYear()}`}
                          onClick={() => pickDay(c)}>{c.getUTCDate()}</button>
                      );
                    })}
                  </div>
                ))}
              </div>
              <div className={styles.chips}>
                <button type="button" className={styles.chip} onClick={() => { setFocusDay(today); pickDay(today); }}>Today</button>
                <button type="button" className={styles.chip} onClick={() => { const t = addDays(today, 1); setFocusDay(t); pickDay(t); }}>Tomorrow</button>
              </div>
            </div>
          )}
          {hasTime && (
            <div className={styles.times}>
              <div className={styles.stepper}>
                <button type="button" className={styles.nav} aria-label="30 minutes earlier" onClick={() => step(-30)}>−</button>
                <input ref={timeBox} className={styles.timeBox} aria-label="Time" inputMode="numeric" placeholder="09:00"
                  value={timeText ?? (current ? clockValue(current) : "")} onChange={e => setTimeText(e.target.value)} onBlur={commitTime}
                  onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); commitTime(); } else if (e.key === "Escape") { e.stopPropagation(); close(true); } }} />
                <button type="button" className={styles.nav} aria-label="30 minutes later" onClick={() => step(30)}>+</button>
              </div>
              <div className={styles.slots} ref={list} role="listbox" aria-label="Times">
                {SLOTS.map(s => {
                  const on = !!current && clockValue(current) === s;
                  return <button key={s} type="button" role="option" aria-selected={on} className={styles.slot} tabIndex={on || (!current && s === "09:00") ? 0 : -1}
                    onClick={() => pickTime(s)} onKeyDown={e => {
                      const i = SLOTS.indexOf(s);
                      const go = (n: number) => { e.preventDefault(); (e.currentTarget.parentElement!.children[Math.max(0, Math.min(47, i + n))] as HTMLElement).focus(); };
                      if (e.key === "ArrowDown") go(1); else if (e.key === "ArrowUp") go(-1); else if (e.key === "Escape") { e.stopPropagation(); close(true); }
                    }}>{s}</button>;
                })}
              </div>
            </div>
          )}
          <div className={styles.foot}><button type="button" data-keep className={styles.done} onClick={() => close(true)}>Done</button></div>
          <span className={styles.sr} role="status" aria-live="polite">{live}</span>
        </div>
      )}
    </div>
  );
}
