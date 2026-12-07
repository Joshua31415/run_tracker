// @vitest-environment happy-dom
import { render, screen } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import type { SyncStatus as Status } from "../api/types";
import { fakeApi } from "../test/fakeApi";
import { testQueryClient, withClient } from "../test/render";
import { SyncStatus } from "./SyncStatus";

const source = { kind: "ssh", last_attempt: 1795095274, last_success: 1795095274, last_error: null };

describe("SyncStatus", () => {
  test("SyncStatus shows a source's warning", async () => {
    const status: Status = {
      running: false,
      next_run: "2026-11-20T07:00:00+01:00",
      sources: [
        { ...source, source: "grid", last_warning: "could not copy the Slurm logs" },
        { ...source, source: "local", last_warning: null },
      ],
    };
    fakeApi({ "/sync/status": () => status });
    render(<SyncStatus />, { wrapper: withClient(testQueryClient()) });
    const marks = await screen.findAllByText("⚠");
    expect(marks).toHaveLength(1);
    expect(marks[0].getAttribute("title")).toBe("could not copy the Slurm logs");
    expect(marks[0].closest(".error")).toBeNull(); // a warning, not styled as an error
    expect(screen.queryByText(/sync failed/)).toBeNull();
  });
});
