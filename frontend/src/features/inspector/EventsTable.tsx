import { useState } from "react";
import type { EventInfo } from "../../api/types";
import { useNow } from "../../hooks/useNow";
import { formatAge } from "../territories/model";
import { ResizableInspectorTable } from "./ResizableInspectorTable";
import s from "./EventsTable.module.css";

const COLUMNS = [
  { key: "type", label: "Type", minWidth: 48, defaultWidth: 48 },
  { key: "event", label: "Event" },
  { key: "age", label: "Age", defaultWidth: 64 },
];

/** The Events tab has the room for one row per event: type, reason, message, count, age. */
const WIDE_COLUMNS = [
  { key: "type", label: "Type", minWidth: 48, defaultWidth: 48 },
  { key: "reason", label: "Reason", minWidth: 96, defaultWidth: 170 },
  { key: "message", label: "Message" },
  { key: "count", label: "Count", minWidth: 56, defaultWidth: 64 },
  { key: "age", label: "Age", defaultWidth: 72 },
];

/** A long message (a raw token, a mount path) shows three lines and the rest on request. */
function EventMessage({ text }: { text: string }) {
  const [all, setAll] = useState(false);
  const long = text.length > 160;
  return (
    <>
      <div className={`${s.ms}${long && !all ? ` ${s.clamp}` : ""}`} title={long && !all ? text : undefined}>{text}</div>
      {long && <button type="button" className={s.more} aria-expanded={all} onClick={() => setAll(!all)}>{all ? "Show less" : "Show all"}</button>}
    </>
  );
}

/**
 * Events as the backend grouped them: Warnings first, then newest first.
 * When listing failed, `error` says why; an empty list would claim there were none.
 */
export function EventsTable({ events, error, view, wide = false }: { events: EventInfo[]; error: string | null; view?: string; wide?: boolean }) {
  const now = useNow(60_000);
  if (error !== null) {
    return <p className={s.error} role="note">{error}</p>;
  }
  if (events.length === 0) return <p className={s.none}>No events</p>;
  return (
    <ResizableInspectorTable tableKey={wide ? "inspector:events:wide" : "inspector:events"} columns={wide ? WIDE_COLUMNS : COLUMNS} className={`${s.ev}${wide ? ` ${s.wideEv}` : ""}`} view={view}>
      <tbody>
        {events.map((e, i) => {
          const warning = e.type === "Warning";
          return (
            <tr key={`${e.type}\u0000${e.reason}\u0000${e.message}\u0000${i}`} className={warning ? s.wa : s.no}>
              <td className={s.ty}>
                <i role="img" aria-label={warning ? "Warning" : e.type} title={e.type} />
              </td>
              {wide ? (
                <>
                  <td><div className={s.rs} title={e.reason || undefined}>{e.reason || "No reason given"}</div></td>
                  <td>{e.message ? <EventMessage text={e.message} /> : <span className={s.none}>No message</span>}</td>
                  <td className={s.x}>{e.count > 1 ? `×${e.count}` : ""}</td>
                </>
              ) : (
                <td>
                  <div className={s.rs} title={e.reason || undefined}>
                    {e.reason || "No reason given"}
                    {e.count > 1 && <> <span className={s.x}>×{e.count}</span></>}
                  </div>
                  {e.message && <EventMessage text={e.message} />}
                </td>
              )}
              <td className={s.ag} title={e.last_seen ?? "Time not reported"}>
                {formatAge(e.last_seen, now)}
              </td>
            </tr>
          );
        })}
      </tbody>
    </ResizableInspectorTable>
  );
}
