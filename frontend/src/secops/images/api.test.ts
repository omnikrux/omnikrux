import { describe, expect, it } from "vitest";
import { toCode, toImageRow, toSearch } from "./api";

const row = { id: "ghcr.io/acme/web", registry: "ghcr.io", repository: "acme/web", source: "running" as const, tags: ["1.0"], workloads: 2, counts: { critical: 0, high: 0, medium: 0, low: 0 }, fixable: 0, worst: null, scanned: true, scanned_at: "2026-12-15T06:00:00Z", signature: { state: "unsigned", signer: "", issuer: "", provenance: null, note: "" }, finding: null, proof: null };

describe("image mapping", () => {
  it("shows a scanned image with no findings as zeros, and an unscanned or pending one as no counts", () => {
    expect(toImageRow(row).counts).toEqual(row.counts);
    expect(toImageRow({ ...row, scanned: false }).counts).toBeNull();
    expect(toImageRow({ ...row, pending: true }).counts).toBeNull();
    expect(toImageRow({ ...row, pending: true }).scanned).toBeNull();
  });
  it("maps a code finding and a search hit", () => {
    const [c] = toCode({ not_checked: [], findings: [{ id: "f", check: "code.secret", severity: "high", title: "Key", repo: { full_name: "acme/api" }, path: ".env", line: 2, fixable: false, target: {} }] });
    expect(c).toMatchObject({ kind: "secret", repo: "acme/api", fixable: false });
    const s = toSearch({ query: "x", truncated: false, matches: [{ package: "openssl", version: "3.0.7", purl: "p", in: { kind: "image", id: "ghcr.io/acme/web", tag: "1.0", running: true } }] }, []);
    expect(s.hits[0]).toMatchObject({ kind: "cluster", imageId: "ghcr.io/acme/web" });
    const w = [1, 2, 3, 4].map(n => ({ cluster: "prod", namespace: "shop", workload: `web${n}` }));
    const many = toSearch({ query: "x", truncated: false, matches: [{ package: "openssl", version: "3.0.7", purl: "p", in: { kind: "image", id: "i", running: true, workloads: [...w, { more: 2 }] } }] }, []);
    expect(many.hits[0].where).toBe("prod/shop/web1, prod/shop/web2, prod/shop/web3 and 3 more");
  });
});
