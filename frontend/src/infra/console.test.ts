import { expect, it } from "vitest";
import { consoleUrl } from "./console";

const base = { provider: "aws", scope: "123456789012", region: "eu-west-1" } as const;

it("builds a console link from type, region and id for a known type", () => {
  expect(consoleUrl({ ...base, type: "ec2:instance", native_id: "i-0abc123" })?.url).toContain("eu-west-1");
  expect(consoleUrl({ ...base, type: "ec2:instance", native_id: "i-0abc123" })?.url).toContain("i-0abc123");
  expect(consoleUrl({ provider: "azure", type: "x", scope: "s", region: "westeurope", native_id: "/subscriptions/s/resourceGroups/g/providers/Microsoft.Compute/virtualMachines/vm" })?.url)
    .toMatch(/^https:\/\/portal\.azure\.com\//);
});

it("gives no link for an unknown type, an unsafe id or an unlinked provider", () => {
  expect(consoleUrl({ ...base, type: "ec2:new-thing", native_id: "x-1" })).toBeNull();
  expect(consoleUrl({ ...base, type: "ec2:instance", native_id: "i-1?x=<script>" })).toBeNull();
  expect(consoleUrl({ provider: "oci", type: "core:instance", scope: "t", region: "r", native_id: "ocid1.instance.x" })).toBeNull();
});
