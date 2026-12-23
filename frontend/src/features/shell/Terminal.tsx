import { useEffect, useRef, type RefObject } from "react";
import { Terminal } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import "@xterm/xterm/css/xterm.css";

/** The dark palette of the Territories terminal. */
const THEME = {
  background: "#05070C",
  foreground: "#B8C0D4",
  cursor: "#B8C0D4",
  cursorAccent: "#05070C",
  selectionBackground: "rgba(43, 209, 209, 0.28)",
  black: "#0B0E17",
  red: "#FF5F6D",
  green: "#3DDC97",
  yellow: "#F2B14A",
  blue: "#5B8CFF",
  magenta: "#8EA6FF",
  cyan: "#2BD1D1",
  white: "#9AA3B8",
  brightBlack: "#646D84",
  brightRed: "#FF9AA3",
  brightGreen: "#7FE8BE",
  brightYellow: "#FFE3A0",
  brightBlue: "#7DB4FF",
  brightMagenta: "#B4C4FF",
  brightCyan: "#B2E6FD",
  brightWhite: "#E9EDF5",
};

const FONT_FAMILY = '"JetBrains Mono Variable", ui-monospace, Consolas, monospace';
const FONT_SIZE = 12.5;

/** Runs `open` once JetBrains Mono can be drawn (at once if it already can, or there's no font API). */
function whenFontReady(open: () => void): () => void {
  const fonts = typeof document === "undefined" ? undefined : document.fonts;
  const spec = `${FONT_SIZE}px "JetBrains Mono Variable"`;
  if (!fonts || fonts.check(spec)) {
    open();
    return () => {};
  }
  let live = true;
  fonts
    .load(spec)
    .catch(() => []) // can't load it: open with the fallback font rather than not at all
    .then(() => {
      if (live) open();
    });
  return () => {
    live = false;
  };
}

/**
 * The terminal both the pod shell and the agent terminal draw: xterm with the Territories palette, fitted to
 * its host, opened once the font is ready. `send` gets the typed keys, `resize` the size.
 * `filter` sees every key down first: return false to keep the key from the terminal (it still reaches the page).
 * Output is written to `termRef` directly, never through React state.
 */
export function useTerminal({ termRef, send, resize, active, filter }: {
  /** Made by the caller, which needs it for the output before the terminal's own calls exist. */
  termRef: RefObject<Terminal | null>;
  send: (data: string) => void;
  resize: (cols: number, rows: number) => void;
  active: boolean;
  filter?: (e: KeyboardEvent) => boolean;
}): RefObject<HTMLDivElement | null> {
  const hostRef = useRef<HTMLDivElement>(null);
  const activeRef = useRef(active);
  activeRef.current = active;
  // The key handler is attached once, with the terminal: it reads this, so it sees the latest.
  const filterRef = useRef(filter);
  filterRef.current = filter;

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    const term = new Terminal({
      fontFamily: FONT_FAMILY,
      fontSize: FONT_SIZE,
      lineHeight: 1.45,
      cursorBlink: true,
      scrollback: 5000,
      theme: THEME,
    });
    const fit = new FitAddon();
    term.loadAddon(fit);
    termRef.current = term; // output written before the terminal opens is kept and shown

    const refit = () => {
      try {
        fit.fit();
      } catch {
        // Not laid out yet (hidden tab); the next resize fits it.
      }
    };
    term.attachCustomKeyEventHandler?.((e) => (e.type !== "keydown" ? true : (filterRef.current?.(e) ?? true)));
    const typed = term.onData((d) => send(d));
    const sized = term.onResize(({ cols, rows }) => resize(cols, rows));
    let watcher: ResizeObserver | null = null;

    // xterm measures its cells once, when it opens: open it after JetBrains Mono has loaded, or the
    // cells take the fallback font's width and the text runs past them.
    const cancelOpen = whenFontReady(() => {
      term.open(host);
      refit();
      resize(term.cols, term.rows);
      if (activeRef.current) term.focus();
      if (typeof ResizeObserver !== "undefined") {
        watcher = new ResizeObserver(refit);
        watcher.observe(host);
      }
    });

    return () => {
      cancelOpen();
      watcher?.disconnect();
      typed.dispose();
      sized.dispose();
      termRef.current = null;
      term.dispose();
    };
  }, [send, resize, termRef]);

  useEffect(() => {
    if (active) termRef.current?.focus();
  }, [active, termRef]);

  return hostRef;
}
