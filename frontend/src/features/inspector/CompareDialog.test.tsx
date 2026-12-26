import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ResourceRow } from "../../api/types";
import CompareDialog from "./CompareDialog";

const row: ResourceRow = { uid: "1", cluster_id: "c1", kind: "Secret", namespace: "a", name: "db", created_at: null, labels: {}, columns: {} };
const other: ResourceRow = { ...row, uid: "2", namespace: "b" };

vi.mock("../../api/useClusters", () => ({ useClusters: () => ({ data: [{ id: "c1", name: "one" }] }) }));
vi.mock("../../api/useWatch", () => ({
  useWatch: () => ({ clusters: { c1: { state: "ready", message: null } }, rows: { c1: new Map([["1", row], ["2", other]]) } }),
}));
vi.mock("../actions/DiffView", () => ({ DiffView: ({ heads }: { heads: [string, string] }) => <p>{heads.join(" | ")}</p> }));

const show = () =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <CompareDialog row={row} kindKey="secrets" provider="kind" onClose={() => {}} />
    </QueryClientProvider>,
  );
const answer = (status: number, body: object) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("CompareDialog", () => {
  it("picks the same name elsewhere and never calls hidden Secret values the same", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => answer(200, { yaml: "data:\n  p: ••••••\n    (3 bytes)\n" })));
    show();
    expect(await screen.findByText("one / a / db | one / b / db")).toBeTruthy();
    expect(screen.getByText("Secret values are hidden, so they can't be compared.")).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/the same|No differences in/);
  });

  it("says which side could not be read, and why", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => (url.includes("namespace=b") ? answer(403, { detail: "You may not read it" }) : answer(200, { yaml: "a: 1\n" }))));
    show();
    expect((await screen.findByRole("alert")).textContent).toBe("Couldn't read one / b / db: You may not read it");
  });
});
