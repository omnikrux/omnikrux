import { useEffect, useRef, useState, type ReactNode } from "react";
import { Swap } from "../../design/Swap";

const SAID_FOR_MS = 1_500;

/**
 * "Copy", then "Copied" for a moment. The text goes to the clipboard only: never logged or stored.
 * A browser that refuses the clipboard is said in words, on the button's title.
 */
export function CopyButton({ text, className, label = "Copy", icons }: { text: string; className?: string; label?: string; icons?: { idle: ReactNode; copied: ReactNode } }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => {
    if (timer.current !== null) clearTimeout(timer.current);
  }, []);

  const say = (next: "copied" | "failed") => {
    setState(next);
    if (timer.current !== null) clearTimeout(timer.current);
    timer.current = setTimeout(() => setState("idle"), SAID_FOR_MS);
  };
  const copy = () => {
    const clipboard = typeof navigator !== "undefined" ? navigator.clipboard : undefined;
    if (!clipboard) return say("failed");
    clipboard.writeText(text).then(() => say("copied"), () => say("failed"));
  };

  return (
    <button
      type="button"
      className={className}
      onClick={copy}
      title={state === "failed" ? "The browser didn't allow the clipboard. Select the text and copy it instead." : undefined}
    >
      <span aria-live="polite" style={icons ? { position: "absolute", width: 1, height: 1, overflow: "hidden", clipPath: "inset(50%)" } : undefined}><Swap face={state} faces={{ idle: label, copied: "Copied", ...(state === "failed" ? { failed: "Couldn't copy" } : {}) }} /></span>
      {icons && (state === "copied" ? icons.copied : icons.idle)}
    </button>
  );
}
