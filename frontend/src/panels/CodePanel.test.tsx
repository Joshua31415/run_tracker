// @vitest-environment happy-dom
import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import type { RunCode } from "../api/types";
import { fakeApi } from "../test/fakeApi";
import { baseRoutes } from "../test/fixtures";
import { renderAt } from "../test/render";
import { CodePanel } from "./CodePanel";

const ID = "grid/exp/run-1";
const DIFF = "diff --git a/train.py b/train.py\n--- a/train.py\n+++ b/train.py\n@@ -1 +1 @@\n-a\n+b\n";

function snapshot(change: Partial<RunCode> = {}): RunCode {
  return {
    kind: "snapshot",
    id: "fe2ec6fb11f816c5",
    created: "2026-11-27T10:00:00+00:00",
    dir: "/runs/exp/run-1/code",
    repos: [
      {
        path: ".",
        remote: "git@host:lab.git",
        branch: "dev/x",
        base: "7b4da299aaaa",
        base_ref: "origin/main",
        head: "a2e08926bbbb",
        files: [{ path: "train.py", diff: DIFF }],
      },
      { path: "lib", remote: null, branch: null, base: "81954d1ecccc", base_ref: null, head: "81954d1ecccc", files: [] },
    ],
    ...change,
  };
}

describe("CodePanel", () => {
  test("a run without recorded code says so", async () => {
    fakeApi({ ...baseRoutes(), "/run/code": () => ({ code: null }) });
    renderAt("/", { "/": <CodePanel runId={ID} /> });
    expect(await screen.findByText(/No code recorded for this run/)).toBeTruthy();
    expect(screen.getByText(/\(see docs\/code-snapshots\.md\)/)).toBeTruthy();
  });

  test("a snapshot shows each repo, the restore command and a file's diff once opened", async () => {
    fakeApi({ ...baseRoutes(), "/run/code": () => ({ code: snapshot() }) });
    renderAt("/", { "/": <CodePanel runId={ID} /> });
    expect(await screen.findByRole("heading", { name: "Code · snapshot fe2ec6fb11f816c5" })).toBeTruthy();
    expect(screen.getByText("code-snapshot restore /runs/exp/run-1/code <new folder>")).toBeTruthy();
    expect(screen.getByText("7b4da299 → HEAD a2e08926")).toBeTruthy();
    expect(screen.getByText("at 81954d1e")).toBeTruthy();
    expect(screen.getByText("no changes")).toBeTruthy();
    expect(screen.queryByText("+b")).toBeNull();
    const summary = screen.getByText("train.py");
    const details = summary.closest("details")!;
    details.open = true;
    fireEvent(details, new Event("toggle"));
    expect((await screen.findByText("+b")).className).toBe("diff-add");
  });

  test("a logged diff warns that it is partial", async () => {
    fakeApi({ ...baseRoutes(), "/run/code": () => ({ code: snapshot({ kind: "logged_diff", id: null }) }) });
    renderAt("/", { "/": <CodePanel runId={ID} /> });
    expect(await screen.findByText(/cannot be rebuilt exactly/)).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Code" })).toBeTruthy();
  });
});
