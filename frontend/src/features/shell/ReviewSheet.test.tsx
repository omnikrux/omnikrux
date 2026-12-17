// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { AgentPlanDialog } from "../../secops/siem/PlanDialogs";
import { ReviewSheet, useConfirm } from "./ReviewSheet";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("does not run while disabled, by button or by Ctrl+Enter, and starts on Cancel", () => {
  const run = vi.fn();
  render(<ReviewSheet title="Remove it?" confirmLabel="Remove" disabled onConfirm={run} onCancel={() => undefined} />);
  expect(document.activeElement).toBe(screen.getByRole("button", { name: "Cancel" }));
  fireEvent.keyDown(screen.getByRole("dialog"), { key: "Enter", ctrlKey: true });
  fireEvent.click(screen.getByRole("button", { name: "Remove" }));
  expect(run).not.toHaveBeenCalled();
});

it("an agent plan with nothing to install holds the keyboard and sends nothing", () => {
  const sent = vi.fn();
  vi.stubGlobal("fetch", sent);
  const plan = { plan_id: "p", approval: "none", machines: [], skipped: [{ id: "m", name: "db", why_not: "no access", command: "install" }] };
  render(<QueryClientProvider client={new QueryClient()}><AgentPlanDialog plan={plan as never} group="default" onClose={() => undefined} /></QueryClientProvider>);
  const dialog = screen.getByRole("dialog");
  expect(dialog.contains(document.activeElement)).toBe(true);
  fireEvent.keyDown(dialog, { key: "Enter", ctrlKey: true });
  expect(sent).not.toHaveBeenCalled();
});

it("a question closed with Escape answers no", async () => {
  const answered = vi.fn();
  function Ask() {
    const [ask, sheet] = useConfirm();
    return <><button onClick={() => void ask({ title: "Sure?", confirmLabel: "Yes" }).then(answered)}>Ask</button>{sheet}</>;
  }
  render(<Ask />);
  fireEvent.click(screen.getByRole("button", { name: "Ask" }));
  fireEvent.keyDown(screen.getByRole("alertdialog"), { key: "Escape" });
  await waitFor(() => expect(answered).toHaveBeenCalledWith(false));
});
