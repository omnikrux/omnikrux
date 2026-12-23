import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { put, type Proposal } from "../shell/assistant";
import { GhostNote, ghostFor } from "./ghost";

const scale: Proposal = { id: "p1", app: "kubernetes", kind: "scale", title: "Scale to 5", ref: { kind: "deployments.apps", cluster: "c1", namespace: "demo", name: "web" } };
const at = { kind: "deployments.apps", cluster: "c1", namespace: "demo", name: "web" };

afterEach(() => act(() => put({ proposals: [] })));

describe("ghostFor", () => {
  it("matches on cluster, namespace, name and kind", () => {
    expect(ghostFor([scale], at)).toEqual([scale]);
    expect(ghostFor([scale], { ...at, cluster: "c2" })).toEqual([]);
    expect(ghostFor([scale], { ...at, namespace: "other" })).toEqual([]);
    expect(ghostFor([scale], { ...at, name: "api" })).toEqual([]);
    expect(ghostFor([scale], { ...at, kind: "pods" })).toEqual([]);
  });
});

describe("GhostNote", () => {
  it("shows what the assistant proposed for this object", () => {
    act(() => put({ proposals: [scale] }));
    render(<GhostNote at={at} />);
    expect(screen.getByRole("note").textContent).toBe("Proposed by the OmniKrux assistantScale to 5");
  });
  it("shows nothing when no proposal matches or the proposal is another app's", () => {
    act(() => put({ proposals: [{ ...scale, app: "infra" }] }));
    const { container } = render(<GhostNote at={at} />);
    expect(container.innerHTML).toBe("");
  });
});

it("does not match a proposal for another kind with the same name", () => {
  expect(ghostFor([{ ...scale, ref: { ...scale.ref, kind: "services" } }], at)).toEqual([]);
  expect(ghostFor([{ ...scale, ref: { ...scale.ref, kind: undefined } }], at)).toEqual([]);
});
