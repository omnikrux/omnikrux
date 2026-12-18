import { useAssistant, type AssistantContext } from "../features/shell/assistant";

/** What is in view: the shown app's own detail when it is the shell's app, else the shell's app and page (never a guess at the object). */
export function useContext_(): AssistantContext | null {
  const b = useAssistant("base"), d = useAssistant("detail");
  return b && d?.app === b.app ? { ...b, ...d, page: d.page ?? b.page, selection: d.selection?.slice(0, 20) } : b;
}
