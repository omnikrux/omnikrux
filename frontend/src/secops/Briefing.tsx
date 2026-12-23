import type { ReactNode } from "react";
import type { Gap } from "../design/Coverage";
import { Reasons, SetupPrompt, Strip, sourceChips, type Setup } from "./Home";
import type { Finding, ScanView } from "./model";
import { Head } from "./parts";
import s from "./Secops.module.css";

type Props = {
  scan: ScanView; admin: boolean;
  findings?: Finding[]; truncated?: boolean; // undefined until read: the tiles show placeholders, never a zero
  top?: ReactNode; // Fix first
  sources?: { total: number; gaps: Gap[]; read?: string[] }; setup?: Setup; // undefined until every source answered
};

/** Only what the top right cannot hold: why the last scan failed. Its state and time are said there, once. */
const sentence = (scan: ScanView) => (scan.state === "idle" && scan.failed ? `${scan.failed} Press Scan now to try again.` : "");

/** The home page: the counts and the sources they rest on, what to fix first, at most one setup prompt. */
export function Briefing({ scan, admin, findings, truncated, top, sources, setup }: Props) {
  const chips = sources && setup ? sourceChips(setup, sources.gaps, sources.read) : undefined;
  return (
    <>
      <Head title="Security briefing">{setup?.Code && sentence(scan)}</Head>
      <Strip findings={findings} truncated={truncated} chips={chips} />
      {sources && <Reasons gaps={sources.gaps} />}
      {top}
      {findings && findings.length > 0 && <p className={s.tiny}><a href="#/secops/findings">All {findings.length}{truncated ? "+" : ""} open findings</a></p>}
      {chips && <SetupPrompt chips={chips} admin={admin} />}
    </>
  );
}
