import type { Entry } from "../chat";

/** The chat as Markdown: its title, the date, then who said what. */
export function asText(title: string, log: Entry[], when = new Date()): string {
  const lines = log.filter(e => (e.k === "user" || e.k === "assistant" || e.k === "applied") && e.text)
    .map(e => e.k === "applied" ? `*Applied: ${e.text}*` : `**${e.k === "user" ? "You" : "OmniKrux assistant"}:**\n\n${e.text}`);
  return `# ${title}\n\n${when.toLocaleDateString([], { dateStyle: "long" })}\n\n${lines.join("\n\n")}\n`;
}
export function saveText(title: string, log: Entry[]) {
  const url = URL.createObjectURL(new Blob([asText(title, log)], { type: "text/markdown" })), a = document.createElement("a");
  a.href = url; a.download = `${title.replace(/[^\w -]+/g, "").trim().slice(0, 60) || "chat"}.md`; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
