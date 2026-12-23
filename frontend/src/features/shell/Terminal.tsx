import { useEffect, useRef, type RefObject } from "react";
import { Terminal } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import type { SearchAddon } from "@xterm/addon-search";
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

/** What the agent terminal asks for on top of the plain terminal; the pod terminal passes none of it. */
export interface TermExtras {
  /** Text size in pixels, changed while the terminal runs. */
  fontSize?: number;
  /** Fills in `find` once the search addon has loaded (a lazy chunk, never part of startup). */
  find?: RefObject<TermFind | null>;
  /** Ctrl+click on an http or https link in the output opens it in a new tab. */
  links?: boolean;
  /** Right click copies a selection, or pastes when nothing is selected. */
  rightClick?: boolean;
}
export interface TermFind {
  next(text: string): boolean;
  prev(text: string): boolean;
  clear(): void;
  onCount(cb: (index: number, count: number) => void): () => void;
}
const MARKS = { matchOverviewRuler: "#F2B14A", activeMatchColorOverviewRuler: "#2BD1D1" };
const DECORATIONS = { ...MARKS, matchBackground: "#5B4A1E", activeMatchBackground: "#1E6E6E" };

/** Opens a link in a new tab, only when it is http or https, and never lets the new page reach this one. */
export function openLink(uri: string) {
  try {
    const url = new URL(uri);
    if (url.protocol === "http:" || url.protocol === "https:") window.open(url.href, "_blank", "noopener,noreferrer");
  } catch { /* not a link */ }
}

/**
 * The terminal both the pod shell and the agent terminal draw: xterm with the Territories palette, fitted to
 * its host, opened once the font is ready. `send` gets the typed keys, `resize` the size.
 * `filter` sees every key down first: return false to keep the key from the terminal (it still reaches the page).
 * Output is written to `termRef` directly, never through React state.
 */
export function useTerminal({ termRef, send, resize, active, filter, extras }: {
  /** Made by the caller, which needs it for the output before the terminal's own calls exist. */
  termRef: RefObject<Terminal | null>;
  send: (data: string) => void;
  resize: (cols: number, rows: number) => void;
  active: boolean;
  filter?: (e: KeyboardEvent) => boolean;
  extras?: TermExtras;
}): RefObject<HTMLDivElement | null> {
  const hostRef = useRef<HTMLDivElement>(null);
  const activeRef = useRef(active);
  activeRef.current = active;
  // The key handler is attached once, with the terminal: it reads this, so it sees the latest.
  const filterRef = useRef(filter);
  filterRef.current = filter;
  const extrasRef = useRef(extras);
  extrasRef.current = extras;
  const refitRef = useRef<() => void>(() => {});

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    const term = new Terminal({
      fontFamily: FONT_FAMILY,
      fontSize: extrasRef.current?.fontSize ?? FONT_SIZE,
      lineHeight: 1.45,
      cursorBlink: true,
      scrollback: 5000,
      allowProposedApi: !!extrasRef.current?.find, // the search addon highlights matches with it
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
    refitRef.current = refit;
    term.attachCustomKeyEventHandler?.((e) => (e.type !== "keydown" ? true : (filterRef.current?.(e) ?? true)));
    const typed = term.onData((d) => send(d));
    const sized = term.onResize(({ cols, rows }) => resize(cols, rows));
    let watcher: ResizeObserver | null = null;
    let disposed = false;
    const first = extrasRef.current;
    if (first?.links) {
      void import("@xterm/addon-web-links").then(({ WebLinksAddon }) => {
        if (!disposed) term.loadAddon(new WebLinksAddon((e, uri) => { if (e.ctrlKey || e.metaKey) openLink(uri); }));
      });
    }
    if (first?.find) {
      void import("@xterm/addon-search").then(({ SearchAddon }) => {
        if (disposed) return;
        const search: SearchAddon = new SearchAddon();
        term.loadAddon(search);
        const options = { decorations: DECORATIONS };
        if (first.find) first.find.current = {
          next: (text) => search.findNext(text, options),
          prev: (text) => search.findPrevious(text, options),
          clear: () => search.clearDecorations(),
          onCount: (cb) => search.onDidChangeResults(({ resultIndex, resultCount }) => cb(resultIndex, resultCount)).dispose,
        };
      });
    }
    const menu = (e: MouseEvent) => {
      e.preventDefault();
      const text = term.getSelection();
      if (text) { void navigator.clipboard?.writeText(text).catch(() => undefined); term.clearSelection(); }
      else void navigator.clipboard?.readText().then((t) => t && term.paste(t)).catch(() => undefined);
    };
    if (first?.rightClick) host.addEventListener("contextmenu", menu);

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
      disposed = true;
      host.removeEventListener("contextmenu", menu);
      if (first?.find) first.find.current = null;
      cancelOpen();
      watcher?.disconnect();
      typed.dispose();
      sized.dispose();
      termRef.current = null;
      term.dispose();
    };
  }, [send, resize, termRef]);

  const size = extras?.fontSize;
  useEffect(() => {
    const term = termRef.current;
    if (!term || size === undefined || term.options.fontSize === size) return;
    term.options.fontSize = size;
    refitRef.current();
  }, [size, termRef]);

  useEffect(() => {
    if (active) termRef.current?.focus();
  }, [active, termRef]);

  return hostRef;
}
