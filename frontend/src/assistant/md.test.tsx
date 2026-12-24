import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Md, numeric, stateOf } from "./Md";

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

describe("Md lists, fences and tables", () => {
  it("accepts any info text after the backticks, and keeps numbers across code", () => {
    const { container } = render(<Md text={"1. do this\n\n```c++ title=x\nint a;\n```\n\n2. do that\n\n3. then this\n\nDone."} />);
    expect(container.querySelectorAll("ol")).toHaveLength(1);
    expect([...container.querySelectorAll("ol > li")].map(l => l.firstChild?.textContent)).toEqual(["do this", "do that", "then this"]);
    expect(container.querySelector("li pre code")?.textContent).toBe("int a;");
    expect(container.querySelector("p")?.textContent).toBe("Done.");
  });
  it("starts at the number it is given and nests an indented item", () => {
    const { container } = render(<Md text={"3. three\n4. four\n\n- a\n  - b\n- c"} />);
    expect(container.querySelector("ol")?.getAttribute("start")).toBe("3");
    expect(container.querySelectorAll("ul ul > li")).toHaveLength(1);
  });
  it("reads |-|-|, an escaped pipe and italic, and leaves a pipe line over --- as text", () => {
    const { container } = render(<Md text={"| a | b |\n|-|-|\n| x\\|y | *z* |\n\nfoo | bar\n---\n\nend"} />);
    expect(container.querySelectorAll("table")).toHaveLength(1);
    expect(container.querySelector("td")?.textContent).toBe("x|y");
    expect(container.querySelector("td em")?.textContent).toBe("z");
    expect(container.querySelector("hr")).not.toBeNull();
    expect(container.textContent).toContain("foo | bar");
  });
  it("a short first paragraph already leads while the answer is still arriving", () => {
    const { container } = render(<Md text="Two pods are failing." live />);
    expect(container.querySelector("p.lead")?.textContent).toBe("Two pods are failing.");
  });

  it("leads with a short first paragraph only when more follows", () => {
    const { container, rerender } = render(<Md text={"Two pods are failing.\n\nThe rest are fine."} />);
    expect(container.querySelector("p.lead")?.textContent).toBe("Two pods are failing.");
    rerender(<Md text="Only one paragraph." />);
    expect(container.querySelector("p.lead")).toBeNull();
    rerender(<Md text={`${"x".repeat(201)}\n\nMore.`} />);
    expect(container.querySelector("p.lead")).toBeNull();
  });
  it("marks the source line, a number column and state words", () => {
    const { container } = render(<Md text={"| Pod | Restarts | State |\n|---|---|---|\n| web | 12 | Running |\n| db | 3 | CrashLoopBackOff |\n| x | 1 | Unknown thing |\n\nRead from Kubernetes at 14:32 UTC."} />);
    expect(container.querySelectorAll("td.n")).toHaveLength(3);
    expect(container.querySelectorAll("td.n")[0].textContent).toBe("12");
    expect([...container.querySelectorAll(".st")].map(e => e.getAttribute("data-s"))).toEqual(["ok", "bad"]);
    expect(container.querySelector("p.src")?.textContent).toBe("Read from Kubernetes at 14:32 UTC.");
  });
  it("knows state words and number columns", () => {
    expect(stateOf("**Running**")).toBe("ok");
    expect(stateOf("Pending")).toBe("warn");
    expect(stateOf("Running fine")).toBeUndefined();
    expect(numeric(["1", "2.5", "40%", "3 ms"])).toBe(true);
    expect(numeric(["1", "a"])).toBe(false);
  });
});
