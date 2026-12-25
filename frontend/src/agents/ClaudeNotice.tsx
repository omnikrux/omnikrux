import { useRef, useState, type ReactNode } from "react";
import { setup } from "../api/mcpSetup";
import { CopyButton } from "../features/inspector/CopyButton";
import { ReviewSheet } from "../features/shell/ReviewSheet";
import { settingsHash } from "../route";
import css from "./Agents.module.css";

/** Where Anthropic says its terms apply to a product that installs or runs Claude Code. */
const ANTHROPIC_TERMS = "https://code.claude.com/docs/en/legal-and-compliance";
const NOT_OFFERED = "Anthropic asks products that install or run Claude Code to accept its Commercial Terms. OmniKrux has not accepted them, so it can't start Claude Code here.";

/** Takes the person to "Connect your own agent" in Settings, where Claude Code is the agent chosen first. */
function toConnect() {
  location.hash = settingsHash("assistant");
  setTimeout(() => document.getElementById("as-connect")?.scrollIntoView?.({ block: "start" }), 300);
}

/** The one notice every way to Claude Code in the terminal shows: it installs and starts nothing. */
function Notice({ onClose }: { onClose: () => void }) {
  const first = useRef<HTMLButtonElement>(null);
  const run = setup("claude-code", `${location.origin}/api/assistant/mcp`, "YOUR_TOKEN").text, check = "claude mcp list";
  return (
    <ReviewSheet title="Claude Code doesn't run in this terminal" wide first={first} onCancel={onClose}>
      <p>{NOT_OFFERED}</p>
      <p>You can use Claude Code on your own computer instead, connected to OmniKrux through MCP:</p>
      <ol className={css.noticeSteps}>
        <li>
          <p>Create a token in Settings, Connect your own agent.</p>
          <div className={css.row}><button ref={first} type="button" className="okx-btn okx-btn--primary okx-btn--sm" onClick={() => { onClose(); toConnect(); }}>Connect your own agent</button></div>
        </li>
        <li>
          <p>Run this in a terminal on your computer:</p>
          <code className={css.cmd} tabIndex={0} aria-label="Command to add OmniKrux to Claude Code">{run}</code>
          <div className={css.row}><CopyButton className="okx-btn okx-btn--sm" text={run} label="Copy command" /></div>
        </li>
        <li>
          <p>Check it:</p>
          <code className={css.cmd}>{check}</code>
          <div className={css.row}><CopyButton className="okx-btn okx-btn--sm" text={check} label="Copy check" /></div>
        </li>
      </ol>
      <div className={css.row}>
        <a href={ANTHROPIC_TERMS} target="_blank" rel="noreferrer">Read Anthropic's page</a>
        <span className={css.grow} />
        <button type="button" className="okx-btn okx-btn--sm" onClick={onClose}>Close</button>
      </div>
    </ReviewSheet>
  );
}

/** `show()` opens the notice, `notice` is rendered once where it is used. Closing returns focus to the button that opened it. */
export function useClaudeNotice(): { show: () => void; notice: ReactNode } {
  const [open, setOpen] = useState(false);
  return { show: () => setOpen(true), notice: open ? <Notice onClose={() => setOpen(false)} /> : null };
}
