/**
 * The CodeMirror kit itself: imported only by `loadCodeMirror`, so neither CodeMirror nor this
 * setup is part of the page's first load.
 */
import { Compartment, EditorState, Prec } from "@codemirror/state";
import {
  EditorView,
  drawSelection,
  highlightActiveLine,
  highlightActiveLineGutter,
  keymap,
  lineNumbers,
  type KeyBinding,
} from "@codemirror/view";
import { defaultKeymap, history, historyKeymap } from "@codemirror/commands";
import { HighlightStyle, bracketMatching, codeFolding, foldEffect, indentOnInput, syntaxHighlighting } from "@codemirror/language";
import { yaml } from "@codemirror/lang-yaml";
import { MergeView } from "@codemirror/merge";
import { tags } from "@lezer/highlight";
import type { CodeMirrorKit, EditorKeys } from "./lazyCodeMirror";

const MONO = '"JetBrains Mono Variable", ui-monospace, monospace';

/**
 * The editor's own keys, ahead of CodeMirror's: Mod-Enter (Ctrl, or Cmd on macOS) reviews the
 * changes and Escape leaves the editor. Both are always handled, so Mod-Enter never inserts a line
 * and Escape never falls through to `simplifySelection`. A held Mod-Enter reviews once: its repeats
 * are swallowed first (a binding's `run` never sees the event), so a refused plan isn't asked for
 * again at key-repeat rate.
 */
export function editorKeymap(keys: EditorKeys): KeyBinding[] {
  return [
    { any: (_view, e) => e.repeat && e.key === "Enter" && (e.ctrlKey || e.metaKey) },
    { key: "Mod-Enter", run: () => { keys.onSubmit(); return true; } },
    { key: "Escape", run: () => { keys.onLeave(); return true; } },
  ];
}

const SERVER_KEYS = /^ {2}(uid|resourceVersion|generation|creationTimestamp|selfLink):/;
const LAST_APPLIED = /^ {4}kubectl\.kubernetes\.io\/last-applied-configuration:/;

/**
 * The lines the server owns in an object's YAML (uid, resourceVersion, generation, creationTimestamp,
 * the last-applied annotation), as ranges of line numbers from 1, each a run to fold away.
 */
export function readOnlyRuns(text: string): { from: number; to: number }[] {
  const lines = text.split("\n");
  const runs: { from: number; to: number }[] = [];
  // Only inside the top-level metadata block: a ConfigMap's own `uid` or `generation` key is data.
  let inMetadata = false;
  for (let i = 0; i < lines.length; i++) {
    if (/^\S/.test(lines[i])) inMetadata = /^metadata:/.test(lines[i]);
    if (!inMetadata) continue;
    const server = SERVER_KEYS.test(lines[i]);
    if (!server && !LAST_APPLIED.test(lines[i])) continue;
    let end = i;
    if (!server) {
      // A long scalar goes on over lines indented deeper than its key.
      for (let j = i + 1; j < lines.length; j++) {
        if (lines[j].trim() !== "" && !lines[j].startsWith("     ")) break;
        if (lines[j].trim() !== "") end = j;
      }
    }
    const last = runs[runs.length - 1];
    if (server && last && last.to === i) last.to = end + 1;
    else runs.push({ from: i + 1, to: end + 1 });
    i = end;
  }
  return runs;
}

export function buildKit(): CodeMirrorKit {
  // The console's palette (tokens.css), so the editor reads as part of the details, not a widget.
  const theme = EditorView.theme(
    {
      "&": { color: "var(--ink)", backgroundColor: "transparent", fontSize: "12px" },
      "&.cm-focused": { outline: "none" },
      ".cm-scroller": { fontFamily: MONO, lineHeight: "1.6" },
      ".cm-content": { caretColor: "var(--focus)", padding: "10px 0" },
      ".cm-cursor, .cm-dropCursor": { borderLeftColor: "var(--focus)" },
      ".cm-gutters": { backgroundColor: "transparent", color: "var(--ink-3)", border: "none", borderRight: "1px solid var(--rule)" },
      ".cm-lineNumbers .cm-gutterElement": { padding: "0 10px 0 12px", minWidth: "4ch" },
      ".cm-activeLine": { backgroundColor: "color-mix(in srgb, var(--surf-2) 55%, transparent)" },
      ".cm-activeLineGutter": { backgroundColor: "transparent", color: "var(--ink-2)" },
      "&.cm-focused > .cm-scroller > .cm-selectionLayer .cm-selectionBackground, .cm-selectionBackground": {
        backgroundColor: "color-mix(in srgb, var(--focus) 26%, transparent)",
      },
      ".cm-matchingBracket": { backgroundColor: "color-mix(in srgb, var(--focus) 20%, transparent)", outline: "none" },
      // The diff: what goes in rose, what comes in green, the changed words a shade stronger.
      "&.cm-merge-a .cm-changedLine, .cm-deletedChunk": { backgroundColor: "color-mix(in srgb, var(--bad) 11%, transparent)" },
      "&.cm-merge-b .cm-changedLine, .cm-inlineChangedLine": { backgroundColor: "color-mix(in srgb, var(--ok) 10%, transparent)" },
      "&.cm-merge-a .cm-changedText, .cm-deletedChunk .cm-deletedText": {
        background: "color-mix(in srgb, var(--bad) 32%, transparent)",
        borderRadius: "2px",
      },
      "&.cm-merge-b .cm-changedText": { background: "color-mix(in srgb, var(--ok) 30%, transparent)", borderRadius: "2px" },
      "&.cm-merge-a .cm-changedLineGutter": { backgroundColor: "var(--bad)" },
      "&.cm-merge-b .cm-changedLineGutter": { backgroundColor: "var(--ok)" },
      ".cm-collapsedLines": {
        padding: "4px 12px",
        background: "var(--surf-2)",
        color: "var(--ink-2)",
        fontFamily: "inherit",
        fontSize: "12px",
        cursor: "pointer",
      },
      ".cm-collapsedLines:before, .cm-collapsedLines:after": { display: "none" },
      // The editor's folded read-only fields: a quiet box, "Show" reads as a link.
      ".cm-readOnlyFold": {
        margin: "2px 0",
        padding: "3px 10px",
        border: "1px solid var(--rule)",
        borderRadius: "6px",
        background: "var(--surf-2)",
        color: "var(--ink-2)",
        font: "inherit",
        cursor: "pointer",
      },
      ".cm-readOnlyFold span": { color: "var(--focus)", textDecoration: "underline" },
    },
    { dark: true },
  );

  const highlight = syntaxHighlighting(
    HighlightStyle.define([
      { tag: [tags.propertyName, tags.definition(tags.propertyName)], color: "var(--focus)" },
      { tag: [tags.string, tags.special(tags.string), tags.content], color: "var(--ink)" },
      { tag: [tags.number, tags.bool, tags.null, tags.atom], color: "var(--ok)" },
      { tag: [tags.comment, tags.lineComment], color: "var(--ink-3)", fontStyle: "italic" },
      { tag: [tags.punctuation, tags.separator, tags.meta, tags.typeName, tags.labelName], color: "var(--ink-3)" },
      { tag: [tags.keyword], color: "var(--warn)" },
    ]),
  );

  const base = [theme, highlight, yaml(), lineNumbers()];

  return {
    mergeView(parent, before, after, wrap) {
      const side = (label: string) => [
        ...base,
        EditorState.readOnly.of(true),
        EditorView.editable.of(false),
        EditorView.contentAttributes.of({ "aria-label": label }),
        ...(wrap ? [EditorView.lineWrapping] : []),
      ];
      const merge = new MergeView({
        a: { doc: before, extensions: side("Before") },
        b: { doc: after, extensions: side("After") },
        parent,
        gutter: true,
        highlightChanges: true,
        collapseUnchanged: { margin: 3, minSize: 6 },
      });
      return { destroy: () => merge.destroy() };
    },
    editor(parent, doc, onChange, label, keys) {
      const locked = new Compartment();
      const editor = new EditorView({
        parent,
        state: EditorState.create({
          doc,
          extensions: [
            ...base,
            locked.of([]),
            EditorView.lineWrapping,
            codeFolding({
              preparePlaceholder: (state, range) => state.doc.lineAt(range.to).number - state.doc.lineAt(range.from).number + 1,
              placeholderDOM: (_view, onclick, lines) => {
                const el = document.createElement("button");
                el.type = "button";
                el.className = "cm-readOnlyFold";
                el.append(`Read-only fields, ${lines} ${lines === 1 ? "line" : "lines"}. `);
                const show = document.createElement("span");
                show.textContent = "Show";
                el.append(show);
                el.onclick = onclick;
                return el;
              },
            }),
            highlightActiveLine(),
            highlightActiveLineGutter(),
            drawSelection(),
            indentOnInput(),
            bracketMatching(),
            history(),
            Prec.highest(keymap.of(editorKeymap(keys))),
            // No Tab binding: Tab moves focus on, so the keyboard is never trapped in the editor.
            keymap.of([...defaultKeymap, ...historyKeymap]),
            EditorState.tabSize.of(2),
            EditorView.contentAttributes.of({ "aria-label": label }),
            EditorView.updateListener.of((u) => {
              if (u.docChanged) onChange(u.state.doc.toString());
            }),
          ],
        }),
      });
      // The server's own fields start folded; the text itself is untouched.
      const folds = readOnlyRuns(doc).map(({ from, to }) => ({ from: editor.state.doc.line(from).from, to: editor.state.doc.line(to).to }));
      if (folds.length) editor.dispatch({ effects: folds.map((f) => foldEffect.of(f)) });
      return {
        focus: () => editor.focus(),
        destroy: () => editor.destroy(),
        setReadOnly: (on) => editor.dispatch({ effects: locked.reconfigure(on ? EditorState.readOnly.of(true) : []) }),
      };
    },
  };
}
