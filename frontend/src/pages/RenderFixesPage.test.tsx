// @vitest-environment happy-dom
import { screen } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import type { RenderFix, RenderFixes } from "../api/types";
import { fakeApi } from "../test/fakeApi";
import { baseRoutes } from "../test/fixtures";
import { renderAt } from "../test/render";
import { RenderFixesPage } from "./RenderFixesPage";

const FIXED: RenderFix = {
  id: "20261207-101500-abc123",
  status: "fixed",
  error: "setup does not match the run: observations.policy: playback has 12 terms",
  lab_commit: "abc",
  checkpoints: [{ run_id: "cluster/walk/2026-12-01_a", checkpoint: "model_5000.pt" }],
  model: "claude-opus-5-5",
  started_at: "2026-12-07T10:15:00",
  finished_at: "2026-12-07T10:40:00",
  summary: "A renamed observation term was not in the key-change record",
  diagnosis: "## Cause\n\nThe term `foot_contact` was renamed.",
  cause: "lab",
  fixed: true,
  verified: true,
  verification: "try-render of cluster/walk/2026-12-01_a: ok",
  follow_up: "Re-render with tracker render --force --run 2026-12-01_a",
  branches: {
    lab: {
      repo: "/lab",
      branch: "render-fix/20261207-101500-abc123",
      base: "b1",
      commit: "c1",
      apply: "git -C /lab diff b1 render-fix/20261207-101500-abc123 | git -C /lab apply",
    },
  },
  cost_usd: 1.234,
  failure: null,
};

function show(answer: RenderFixes) {
  fakeApi({ ...baseRoutes(), "/render/fixes": () => answer });
  renderAt("/render-fixes", { "/render-fixes": <RenderFixesPage />, "/run": <p>run page</p> });
}

describe("RenderFixesPage", () => {
  test("shows a fix with its diagnosis, the failed checkpoints and the command that applies it", async () => {
    show({ enabled: true, running: false, current: null, fixes: [FIXED] });
    expect(await screen.findByText("Fix on a branch")).toBeTruthy();
    expect(screen.getByText("verified with a test render")).toBeTruthy();
    expect(screen.getByText(FIXED.summary!)).toBeTruthy();
    expect(screen.getByText(FIXED.branches.lab.apply)).toBeTruthy();
    expect(screen.getByRole("link", { name: "cluster/walk/2026-12-01_a" })).toBeTruthy();
    expect(await screen.findByRole("heading", { name: "Cause" })).toBeTruthy(); // the Markdown diagnosis
    expect(screen.getByText(/\$1\.23/)).toBeTruthy();
  });

  test("says what Claude investigates now, and why an investigation failed", async () => {
    const failed: RenderFix = { ...FIXED, id: "x", status: "failed", branches: {}, summary: null, diagnosis: null,
      failure: "Claude CLI timed out after 60 min", cost_usd: null, verified: null };
    show({ enabled: true, running: true, current: "boom: the simulator crashed", fixes: [failed] });
    expect(await screen.findByText("Claude is investigating: boom: the simulator crashed")).toBeTruthy();
    expect(screen.getByText("Investigation failed")).toBeTruthy();
    expect(screen.getByText("Claude CLI timed out after 60 min")).toBeTruthy();
  });

  test("off and empty", async () => {
    show({ enabled: false, running: false, current: null, fixes: [] });
    expect(await screen.findByText(/Off: config.toml has no \[render.fix\] section/)).toBeTruthy();
    expect(screen.getByText(/No investigations yet/)).toBeTruthy();
  });
});
