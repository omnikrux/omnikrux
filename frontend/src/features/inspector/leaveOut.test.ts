import { describe, expect, it } from "vitest";
import { leaveOut } from "./leaveOut";

const YAML = `apiVersion: apps/v1
kind: Deployment
metadata:
  annotations:
    kubectl.kubernetes.io/last-applied-configuration: '{"a":1,

      "status":2}'
  creationTimestamp: '2026-01-01T00:00:00Z'
  generation: 3
  name: web
  namespace: demo
  ownerReferences:
  - uid: kept-in-a-reference
  resourceVersion: '12'
  uid: abc
spec:
  template:
    metadata:
      creationTimestamp: null
    spec:
      containers:
      - image: nginx:1.29
        name: web
status:
  conditions:
  - type: Available
  replicas: 1
`;

describe("leaveOut", () => {
  it("drops what the cluster fills in and nothing else", () => {
    expect(leaveOut(YAML)).toBe(`apiVersion: apps/v1
kind: Deployment
metadata:
  name: web
  namespace: demo
  ownerReferences:
  - uid: kept-in-a-reference
spec:
  template:
    metadata:
      creationTimestamp: null
    spec:
      containers:
      - image: nginx:1.29
        name: web
`);
  });

  it("keeps the other annotations, and data keys that look like the dropped fields", () => {
    const yaml = "data:\n  uid: a\n  status: b\nmetadata:\n  annotations:\n    note: kept\n  name: x\n";
    expect(leaveOut(yaml)).toBe(yaml);
  });
});
