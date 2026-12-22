// The changes between two dashboards as a short list, with the JSON diff folded behind "Show as JSON".
import { useState } from "react";
import { changeWords } from "./changeWords";
import { JsonDiff } from "./JsonDiff";
import { dashboardJson, type DashboardSpec } from "./schema";
import s from "./JsonDiff.module.css";

export function ChangedInWords({ before, after, beforeLabel, afterLabel, none = "No differences." }: {
  before: DashboardSpec;
  after: DashboardSpec;
  beforeLabel: string;
  afterLabel: string;
  none?: string;
}) {
  const [json, setJson] = useState(false);
  const words = changeWords(before, after);
  return (
    <div className={s.words}>
      {words.length === 0 ? <p className={s.note}>{none}</p> : <ul className={s.wordList}>{words.map((w, i) => <li key={i}>{w}</li>)}</ul>}
      <details onToggle={(e) => setJson(e.currentTarget.open)}>
        <summary className={s.showJson}>Show as JSON</summary>
        {json && <JsonDiff before={dashboardJson(before)} after={dashboardJson(after)} beforeLabel={beforeLabel} afterLabel={afterLabel} />}
      </details>
    </div>
  );
}
