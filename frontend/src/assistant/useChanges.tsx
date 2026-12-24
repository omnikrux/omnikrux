import { useEffect, useRef, useState } from "react";
import { deleteEmpty, postEmpty } from "../api/http";
import { get, put, useAssistant } from "../features/shell/assistant";
import type { Draft } from "./api";
import { answeringId, appliedLine, set as setChat, send, useChat } from "./chat";
import { useReview, type Applied } from "./review";

/** The turn the window sends by itself once a draft with a next step is applied: what was applied, what it made, what comes next. */
const carry = (d: Draft, r: Applied) => {
  const m = r.made && [r.made.name && `"${r.made.name}"`, r.made.id && `id ${r.made.id}`].filter(Boolean).join(", ");
  // Quoted as a report, never as the person's request: the title, the name and the next step are not the person's words.
  return `The change "${d.title}" was applied.${m ? ` It made ${m}.` : ""} The next step you planned, in your words: "${d.then}" Prepare only that step, and only if it still fits what I asked for.`;
};

/** The prepared changes of the open chat and what happens when one is reviewed: shared by the window and the page. */
export function useChanges(model: string | undefined, qc: Parameters<typeof send>[1]["qc"]) {
  const conv = useChat("conv"), busy = useChat("busy"), proposals = useAssistant("proposals") as Draft[];
  const { review, sheet } = useReview();
  const done = useRef(new Set<string>()), carried = useRef(new Set<string>()), convNow = useRef(conv);
  const [next, setNext] = useState<{ conv: string; words: string; step: string } | null>(null);
  convNow.current = conv;

  const remove = async (d: Draft) => { done.current.add(d.id); put({ proposals: get("proposals").filter(p => p.id !== d.id) }); try { await deleteEmpty(`/api/assistant/proposals/${encodeURIComponent(d.id)}`); } catch { /* it expires anyway */ } };
  // Applied, not dismissed: the person's own agent reads which, and what was made (change_status).
  const onReview = async (d: Draft) => {
    const r = await review(d);
    if (!r) return;
    // The line goes where the change happened; another conversation's shows when it is opened (the server keeps it).
    if (!d.conversation_id || d.conversation_id === convNow.current) setChat({ log: (l => { // above an answer still being written, as the server saves it
      const line = appliedLine(d.title, d.app, d.kind, r.made?.id, r.at, d.id), at = l.findIndex(e => e.id === answeringId());
      return at < 0 ? [...l, line] : [...l.slice(0, at), line, ...l.slice(at)];
    })(getLog()) });
    setChat({ announce: `Applied: ${d.title}` });
    put({ proposals: get("proposals").filter(p => p.id !== d.id) });
    // Kept off the list here even if marking it fails, so a refresh never offers a done change again; one retry.
    done.current.add(d.id);
    const mark = () => postEmpty(`/api/assistant/proposals/${encodeURIComponent(d.id)}/applied`, r.made ?? {});
    const marked = mark().catch(mark).catch(() => { /* it expires anyway */ });
    // Carry on once, and only in the conversation that is open: never without `then`, after a failed apply or a dismiss.
    if (d.then && d.conversation_id && d.conversation_id === convNow.current && !carried.current.has(d.id)) { carried.current.add(d.id); await marked; setNext({ conv: d.conversation_id, words: carry(d, r), step: d.then }); }
  };
  useEffect(() => {
    if (!next) return;
    if (next.conv !== conv) setNext(null);
    else if (!busy && model) { setNext(null); void send(next.words, { step: next.step, model, qc }); }
  }, [next, conv, busy, model, qc]);

  // A change from the person's own agent (MCP) has no conversation and waits here too.
  const ordered = proposals.filter(p => !done.current.has(p.id)).sort((a, b) => String(a.created_at).localeCompare(String(b.created_at)));
  const mine = ordered.filter(p => !p.conversation_id || p.conversation_id === conv);
  return { ordered, mine, onReview, remove, sheet };
}
import { chat } from "./chat";
const getLog = () => chat().log;
