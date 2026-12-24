import { lazy, Suspense } from "react";

const ChatPage = lazy(() => import("./page/ChatPage"));
/** The Chat page, at #/assistant and #/assistant/<id>. The window in the corner is the same chat in a small frame. */
export default function AssistantApp() {
  return <Suspense fallback={<p style={{ margin: 24, color: "var(--ink-3)", fontSize: 13 }} role="status">Loading the chat…</p>}><ChatPage /></Suspense>;
}
