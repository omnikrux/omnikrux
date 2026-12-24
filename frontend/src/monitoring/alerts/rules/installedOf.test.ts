import { describe, expect, it } from "vitest";
import type { CapabilityOut } from "../api";
import { installedOf } from "./RuleDetailsFields";

const cap = (over: Partial<CapabilityOut>): CapabilityOut => ({
  project_id: "p1", project_name: "Shop", source_id: "s1", source_name: "Prometheus",
  tool: "prometheus_rule", reason: null, installed_by_omnikrux: true, ...over,
});

describe("installedOf", () => {
  it("is not known while a tool OmniKrux installed does not answer", () => {
    expect(installedOf([cap({}), cap({ tool: null, reason: "Does not answer.", installed_by_omnikrux: true })])).toBeNull();
  });
  it("is none when no tool is OmniKrux's, and all when every tool is", () => {
    expect(installedOf([cap({ installed_by_omnikrux: false })])).toBe("none");
    expect(installedOf([cap({})])).toBe("all");
    expect(installedOf(undefined)).toBe("none");
  });
});
