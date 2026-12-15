import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { duration, percent, type PipelineList, type PipelineRow } from "./api";
import { PipelineDetailPage } from "./PipelineDetailPage";
import { PipelinesPage } from "./PipelinesPage";

afterEach(cleanup);
const repo = { id: "r1", full_name: "acme/web", url: null, platform: "github" as const };
const stats = { runs: 10, success_rate: 0.8, flaky_rate: 0.1, flaky_jobs: [{ job: "e2e", times: 3 }], p50_seconds: 95, p95_seconds: 400, queue_p50_seconds: 5, minutes: 120, slowest_steps: [{ job: "build", step: "install", p50_seconds: 70 }] };
const row: PipelineRow = { repo, pipeline: "ci.yml", weekly: [1, null, 0.5], ...stats };
const data: PipelineList = { days: 30, read: true, pipelines: [row, { ...row, pipeline: "new.yml", runs: 0, success_rate: null, weekly: [] }], minutes_by_platform: { github: 120 }, not_read: [{ repo: { ...repo, id: "r2", full_name: "acme/api" }, need: "Actions read on the repo" }] };

describe("Pipelines", () => {
  it("formats a missing rate as a dash, never 0%", () => {
    expect(percent(null)).toBe("-");
    expect(percent(0)).toBe("0%");
    expect(duration(95)).toBe("1m 35s");
  });
  it("shows rows, greyed unreadable repos with the right, and opens a pipeline", () => {
    const onOpen = vi.fn();
    render(<PipelinesPage data={data} days={30} onDays={() => {}} gaps={[]} onOpen={onOpen} />);
    expect(screen.getByText("Not read. Add: Actions read on the repo")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "ci.yml" }));
    expect(onOpen).toHaveBeenCalledWith(row);
    expect(screen.getByRole("button", { name: "90 days" })).toBeTruthy();
  });
  it("explains the empty state instead of showing zeros", () => {
    render(<PipelinesPage data={{ ...data, read: false, pipelines: [], not_read: [] }} days={30} onDays={() => {}} gaps={[]} onOpen={() => {}} />);
    expect(screen.getByText("No runs read yet")).toBeTruthy();
  });
  it("lists the findings of a pipeline", () => {
    const onFinding = vi.fn();
    render(<PipelineDetailPage data={{ ...row, latest: [], findings: [{ id: "f1", title: "Cache poisoning", severity: "high", check: "x", fixable: true }] }} onBack={() => {}} onFinding={onFinding} />);
    fireEvent.click(screen.getByRole("button", { name: "Cache poisoning" }));
    expect(onFinding).toHaveBeenCalledWith("f1");
  });
});
