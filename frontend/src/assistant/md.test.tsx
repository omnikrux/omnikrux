import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Md } from "./Md";

describe("Md", () => {
  it("draws bold, code, lists and inside links", () => {
    const { container } = render(<Md text={"A **bold** and `code`.\n\n- one\n- two\n\nSee [pods](#kind=pods?cluster=a&namespace=b&name=c)."} />);
    expect(container.querySelector("strong")?.textContent).toBe("bold");
    expect(container.querySelector("code")?.textContent).toBe("code");
    expect(container.querySelectorAll("li")).toHaveLength(2);
    expect(screen.getByRole("link", { name: "pods" }).getAttribute("href")).toBe("#kind=pods?cluster=a&namespace=b&name=c");
  });
  it("keeps only addresses the app's route parser knows", () => {
    const { container } = render(<Md text={"[api](/api/hub/me) [nope](#/nope) [mon](#/monitoring) [raw](#kind=pods?cluster=a)"} />);
    expect([...container.querySelectorAll("a")].map(a => a.textContent)).toEqual(["mon", "raw"]);
  });
  it("never draws raw HTML, script links or outside links", () => {
    const { container } = render(<Md text={'<script>alert(1)</script><img src=x onerror=alert(1)> [a](javascript:alert(1)) [b](https://evil.example/x) [c](#/) [d](//evil.example)'} />);
    expect(container.querySelector("script,img,a")).toBeNull();
    expect(container.textContent).toContain("<script>");
    expect(container.textContent).toContain("b");
  });
});

describe("Md blocks", () => {
  it("draws headings, quotes, fenced code with Copy and tables", () => {
    const { container } = render(<Md text={"## Summary\n\n> careful\n\n```yaml\nreplicas: 3\n```\n\n| a | b |\n|---|---|\n| 1 | **2** |\n| 3 | 4 |\n"} />);
    expect(container.querySelector("h4")?.textContent).toBe("Summary");
    expect(container.querySelector("blockquote")?.textContent).toBe("careful");
    expect(container.querySelector("pre code")?.textContent).toBe("replicas: 3");
    expect(screen.getByRole("button", { name: "Copy code" })).toBeTruthy();
    expect([...container.querySelectorAll("th")].map(h => h.textContent)).toEqual(["a", "b"]);
    expect(container.querySelectorAll("tbody tr")).toHaveLength(2);
    expect(container.querySelector("td strong")?.textContent).toBe("2");
    expect(container.textContent).not.toContain("```");
  });
  it("leaves a lone pipe line as text and keeps code content unrendered", () => {
    const { container } = render(<Md text={"a | b\n\n```\n**not bold** <b>x</b>\n```"} />);
    expect(container.querySelector("table")).toBeNull();
    expect(container.querySelector("pre code")?.textContent).toBe("**not bold** <b>x</b>");
    expect(container.querySelector("b,strong")).toBeNull();
  });
});
