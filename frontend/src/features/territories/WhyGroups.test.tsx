import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { KindInfo, ResourceRow } from "../../api/types";
import { compileFilters, NO_FILTER, type Territory } from "./model";
import { WhyGroups } from "./WhyGroups";

afterEach(cleanup);

const kind = { key: "pods", columns: [{ key: "name", label: "Name", type: "text" }] } as KindInfo;
const row = (name: string, cause?: string) =>
  ({ uid: name, cluster_id: "c1", kind: "Pod", namespace: "shop", name, created_at: null, labels: {}, columns: cause ? { cause } : {} }) as ResourceRow;
const rows = [row("a", "image not found"), row("b", "image not found"), row("c", "keeps crashing"), row("d")];
const territories = [{ state: "ready", rows }] as unknown as Territory[];

describe("pods by cause", () => {
  it("counts the causes and filters on a press", () => {
    const filter = vi.fn();
    render(<WhyGroups territories={territories} filters={NO_FILTER} kind={kind} onColumnFilter={filter} />);
    expect(screen.getAllByRole("button").map((b) => b.textContent)).toEqual(["2 Pods: image not found", "1 Pod: keeps crashing"]);
    fireEvent.click(screen.getByRole("button", { name: /crashing/ }));
    expect(filter).toHaveBeenCalledWith("cause", { key: "cause", op: "oneOf", values: ["keeps crashing"] });
  });

  it("keeps the other causes while one is picked, and the filter shows only its Pods", () => {
    const filter = vi.fn();
    const picked = { ...NO_FILTER, columns: [{ key: "cause", op: "oneOf" as const, values: ["keeps crashing"] }] };
    render(<WhyGroups territories={territories} filters={picked} kind={kind} onColumnFilter={filter} />);
    expect(screen.getAllByRole("button")).toHaveLength(2);
    fireEvent.click(screen.getByRole("button", { name: /crashing/ }));
    expect(filter).toHaveBeenCalledWith("cause", null);
    expect(rows.filter(compileFilters(picked, kind, new Date())).map((r) => r.name)).toEqual(["c"]);
  });

  it("is not there when every Pod is well", () => {
    render(<WhyGroups territories={[{ state: "ready", rows: [row("d")] }] as unknown as Territory[]} filters={NO_FILTER} kind={kind} onColumnFilter={vi.fn()} />);
    expect(screen.queryByRole("group")).toBeNull();
  });
});
