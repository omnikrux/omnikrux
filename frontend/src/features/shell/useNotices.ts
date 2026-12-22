import { appName } from "./apps";
import { useCallback, useEffect, useRef, useState } from "react";
import { clearReadNotices, dismissNotice, getNotices, readAllNotices, readNotice, words, type Notice } from "../settings/api/hubAccounts";

const POLL_MS = 20000;
const SHOWN = "omnikrux.notices.shown";
const MAX_BROWSER = 3;

export const canNotify = () => typeof Notification !== "undefined" && window.isSecureContext === true;

const storage = {
  get: (): number | null => { try { const v = window.localStorage.getItem(SHOWN); return v === null || !Number.isFinite(Number(v)) ? null : Number(v); } catch { return null; } },
  set: (n: number) => { try { window.localStorage.setItem(SHOWN, String(n)); } catch { /* private mode: this tab alone decides */ } },
};

/**
 * One browser notification per notice across tabs: a tab shows only notices above the highest id any tab
 * has shown, and writes that mark first. shortcut: two tabs polling in the same instant can both pass the
 * check; storage events would close it, upgrade if duplicates are reported.
 */
function showInBrowser(list: Notice[], first: boolean): void {
  const stored = storage.get();
  const fresh = list.filter(n => !n.read);
  if (stored === null && first) { storage.set(Math.max(0, ...list.map(n => n.id))); return; } // a new browser: what is already there is not news
  if (!canNotify() || Notification.permission !== "granted") return;
  const news = fresh.filter(n => n.id > (stored ?? 0)).sort((a, b) => a.id - b.id);
  if (news.length === 0) return;
  storage.set(news[news.length - 1].id);
  for (const n of news.slice(0, MAX_BROWSER)) new Notification(n.title, { body: appName(n.app), tag: `omnikrux-notice-${n.id}` });
  if (news.length > MAX_BROWSER) new Notification(`${news.length - MAX_BROWSER} more in OmniKrux`, { tag: "omnikrux-notice-more" });
}

/** Two notices that say the same thing to the same place. */
const key = (n: Notice) => [n.app, n.title, n.link].join("|");
/** The list with repeats folded into the newest, and how many each stands for. */
export function folded(list: Notice[]): { n: Notice; count: number }[] {
  const out = new Map<string, { n: Notice; count: number }>();
  for (const n of list) { const hit = out.get(key(n)); if (hit) { hit.count++; if (!n.read) hit.n = { ...hit.n, read: false }; } else out.set(key(n), { n, count: 1 }); }
  return [...out.values()];
}

/** The hub's notices, newest first, refreshed every 20 s while the tab is visible, and when it gets focus or shows again. */
export function useNotices() {
  const [notices, setNotices] = useState<Notice[]>([]);
  const [failed, setFailed] = useState(false);
  const [loadedAt, setLoadedAt] = useState<Date | null>(null);
  const [problem, setProblem] = useState("");
  const first = useRef(true);
  // Only the newest started request may apply its answer: an older one holds a list from before a mark as read.
  const newest = useRef(0);

  const load = useCallback(async () => {
    const mine = ++newest.current;
    try {
      const list = await getNotices();
      if (mine !== newest.current) return;
      setNotices(list); setFailed(false); setLoadedAt(new Date());
      showInBrowser(list, first.current);
      first.current = false;
    } catch { if (mine === newest.current) setFailed(true); }
  }, []);
  useEffect(() => {
    void load();
    const timer = setInterval(() => { if (!document.hidden) void load(); }, POLL_MS); // a hidden tab asks nothing
    const onFocus = () => void load();
    const onVisible = () => { if (!document.hidden) void load(); };
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onVisible);
    return () => { clearInterval(timer); window.removeEventListener("focus", onFocus); document.removeEventListener("visibilitychange", onVisible); };
  }, [load]);

  const markRead = useCallback(async (id: number) => {
    const hit = notices.find(n => n.id === id);
    if (!hit) return; // already gone after a refresh
    const k = key(hit);
    const ids = notices.filter(m => key(m) === k).map(m => m.id);
    newest.current++;
    setNotices(old => old.map(n => ids.includes(n.id) ? { ...n, read: true } : n));
    try { for (const i of ids) await readNotice(i); } catch { void load(); }
  }, [load, notices]);
  const markAllRead = useCallback(async () => {
    newest.current++;
    setNotices(old => old.map(n => ({ ...n, read: true })));
    try { await readAllNotices(); } catch { void load(); }
  }, [load]);

  // Removed from the list at once; a refusal puts them back and says why.
  const remove = useCallback(async (gone: Notice[], send: () => Promise<void>, what: string) => {
    const ids = new Set(gone.map(n => n.id));
    newest.current++;
    setProblem("");
    setNotices(old => old.filter(n => !ids.has(n.id)));
    // The reload also drops the answer of a poll that left before the removal was saved.
    try { await send(); void load(); } catch (err) {
      setNotices(old => [...old.filter(n => !ids.has(n.id)), ...gone].sort((a, b) => b.id - a.id));
      setProblem(`Could not ${what}. ${words(err)}`);
      void load();
    }
  }, [load]);
  // The same notice repeated (one break-glass warning per sign-in) is shown once: dismissing it dismisses every repeat.
  const dismiss = useCallback((n: Notice) => { const same = notices.filter(m => key(m) === key(n)); return remove(same, async () => { for (const m of same) await dismissNotice(m.id); }, `dismiss "${n.title}"`); }, [remove, notices]);
  const clearRead = useCallback(() => remove(notices.filter(n => n.read), clearReadNotices, "clear read notices"), [remove, notices]);
  const forgetProblem = useCallback(() => setProblem(""), []);

  return { notices, unread: notices.filter(n => !n.read).length, failed, loadedAt, problem, markRead, markAllRead, dismiss, clearRead, forgetProblem };
}
