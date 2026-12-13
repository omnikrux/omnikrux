import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import Form from "./Form";

it("asks for a missing extra in plain words", () => {
  const def = { key: "web", type: "vm", provider: "vsphere", account_id: "a1", region: "Lab", core: {}, extras: {}, links: [], adopted_from: null };
  const env = { secrets: [], last_apply_at: null };
  const problems = [{ key: "web", field: "extras.resource_pool_id", message: "Resource pool is needed." }];
  const { container } = render(<Form def={def as never} defs={[def as never]} before={undefined} env={env as never} problems={problems} onChange={() => {}} onRename={() => {}} onDelete={() => {}} />);
  expect(screen.getByLabelText("Resource pool")).toHaveProperty("value", "");
  expect(container.textContent).not.toContain("resource_pool_id");
});
