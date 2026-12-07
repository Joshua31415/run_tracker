// @vitest-environment happy-dom
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import type { SyncStatus } from "../api/types";
import { fakeApi } from "../test/fakeApi";
import { testQueryClient, withClient } from "../test/render";
import { EmptyRuns } from "./EmptyRuns";

const source = { kind: "ssh", last_attempt: 1795095274, last_success: null, last_error: null, last_warning: null };
const status = (sources: SyncStatus["sources"]): SyncStatus => ({ running: false, next_run: "2026-11-20T07:00:00+01:00", sources });

function show(sync: () => unknown) {
  const api = fakeApi({ "/sync/status": sync, "POST /sync/run": () => ({ started: true }) });
  render(<EmptyRuns />, { wrapper: withClient(testQueryClient()) });
  return api;
}

describe("EmptyRuns", () => {
  test("with no sources, says to add a [[sources]] block and restart", async () => {
    show(() => status([]));
    const message = await screen.findByText(/No sources are configured/);
    expect(message.textContent).toBe(
      "No sources are configured. Add a [[sources]] block to the config file, then restart the server.",
    );
    expect(screen.queryByRole("button", { name: "Sync now" })).toBeNull();
  });

  test("a source whose last sync failed shows its error and Sync now", async () => {
    const api = show(() => status([{ ...source, source: "grid", last_error: "ssh: connection refused" }]));
    expect(await screen.findByText(/grid/)).toBeTruthy();
    expect(screen.getByText(/ssh: connection refused/)).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Sync now" }));
    await screen.findByText(/grid/);
    expect(api.requests.some((r) => r.method === "POST" && r.path === "/sync/run")).toBe(true);
  });

  test("lists every failing source, not the ones that worked", async () => {
    show(() => status([
      { ...source, source: "grid", last_error: "boom" },
      { ...source, source: "local", kind: "local", last_success: 1 },
    ]));
    await screen.findByText(/boom/);
    expect(screen.queryByText(/local/)).toBeNull();
  });

  test("otherwise says the runs are not indexed yet", async () => {
    show(() => status([{ ...source, source: "grid", last_success: 1795095274 }]));
    expect(await screen.findByText(/No runs are indexed yet\. Press “Sync now”/)).toBeTruthy();
  });

  test("while a sync or index build runs, says the runs appear when the index is built", async () => {
    show(() => ({ ...status([{ ...source, source: "grid", last_success: 1795095274 }]), running: true }));
    expect(
      await screen.findByText("The index is being built. The runs appear here when it is done."),
    ).toBeTruthy();
    expect(screen.queryByText(/Sync now/)).toBeNull();
  });

  test("while the sync status is unknown, shows that text", async () => {
    show(() => new Promise(() => {}));
    expect(await screen.findByText(/No runs are indexed yet/)).toBeTruthy();
  });
});
