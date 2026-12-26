import { useEffect, useState } from "react";
import type { LogMessage, Why } from "../../api/types";
import { isMarker } from "../logs/logBuffer";
import { logsUrl } from "../logs/useLogStream";
import s from "./WhyBanner.module.css";

const LINES = 5;

/**
 * The last lines of a crashed run, read once through the log socket. No right to read logs, no
 * lines or any error: nothing is shown, the sentence above already stands on its own.
 */
function useCrashTail(cluster: string, namespace: string, pod: string, container: string | null, previous: boolean): string[] {
  const [lines, setLines] = useState<string[]>([]);
  useEffect(() => {
    setLines([]);
    if (container === null) return;
    const ws = new WebSocket(`${logsUrl({ cluster, namespace, pod, container, previous, follow: false }, null)}&tail_lines=${LINES}`);
    let got: string[] = [];
    ws.onmessage = (ev: MessageEvent) => {
      let msg: LogMessage;
      try {
        msg = JSON.parse(ev.data as string) as LogMessage;
      } catch {
        return;
      }
      if (msg?.type === "lines") {
        got = [...got, ...msg.lines.flatMap((l) => (isMarker(l) ? [] : [l.text]))].slice(-LINES);
        setLines(got);
      } else if (msg?.type === "status" && msg.state === "error") {
        setLines([]);
      }
    };
    return () => {
      ws.onmessage = null;
      ws.close();
    };
  }, [cluster, namespace, pod, container, previous]);
  return lines;
}

/** On top of an unhealthy pod's details: what is wrong, in one sentence, and where to look. */
export function WhyBanner({ why, clusterId, namespace, pod, onLogs, onEvents }: {
  why: Why;
  clusterId: string;
  namespace: string;
  pod: string;
  onLogs?: (container: string, previous?: boolean) => void;
  onEvents?: () => void;
}) {
  const crashed = why.log === "previous";
  // A run that ended has last lines worth showing; a failing check's container is still running.
  const ran = why.log !== null && why.key !== "ready_check" && why.key !== "start_check";
  const tail = useCrashTail(clusterId, namespace, pod, ran ? why.container : null, crashed);
  const { container } = why;
  return (
    <section className={s.why} aria-label="Why it fails">
      <div className={s.top}>
        <p className={s.sentence}>{why.sentence}</p>
        <div className={s.actions}>
          {why.log && container !== null && onLogs && (
            <button type="button" className={s.btn} onClick={() => onLogs(container, crashed)}>
              {crashed ? "Logs of the last run" : "Logs"}
            </button>
          )}
          {onEvents && <button type="button" className={s.btn} onClick={onEvents}>Events</button>}
        </div>
      </div>
      {tail.length > 0 && (
        <pre className={s.tail} tabIndex={0} aria-label="Last lines of the crashed run">{tail.join("\n")}</pre>
      )}
    </section>
  );
}
