// @vitest-environment happy-dom
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { act } from "react";
import { describe, expect, test, vi } from "vitest";
import { queryKeys } from "../api/hooks";
import type { DeletedRun, ServerInfo } from "../api/types";
import { fakeApi } from "../test/fakeApi";
import { bareServerInfo, baseRoutes, serverInfo } from "../test/fixtures";
import { renderAt } from "../test/render";
import { DeletedRunsPage } from "./DeletedRunsPage";

const pages = { "/deleted": <DeletedRunsPage />, "/": <p>Runs table</p> };

const onDisk = (name: string): DeletedRun => ({ run_id: `grid/exp/${name}`, deleted_at: 1, purged_at: null, purge_after: 2, local: false });
const removed = (name: string): DeletedRun => ({ run_id: `grid/exp/${name}`, deleted_at: 1, purged_at: 2, purge_after: 2, local: false });

/** The page with these deleted runs listed; restore and purge answer the list without the runs
 * restored, or with the runs purged. */
async function showPage(runs: DeletedRun[], info: ServerInfo = serverInfo()) {
  let list = runs;
  const api = fakeApi({
    ...baseRoutes(),
    "/server/info": () => info,
    "/runs/deleted": () => list,
    "POST /runs/restore": ({ body }) => {
      const ids = (body as { ids: string[] }).ids;
      list = list.filter((r) => !ids.includes(r.run_id));
      return list;
    },
    "POST /runs/purge": ({ body }) => {
      const ids = (body as { ids: string[] }).ids;
      list = list.map((r) => (ids.includes(r.run_id) ? { ...r, purged_at: 3 } : r));
      return list;
    },
  });
  const rendered = renderAt("/deleted", pages);
  await screen.findByText(runs[0].run_id);
  return { api, ...rendered, setList: (next: DeletedRun[]) => (list = next) };
}

const checkbox = (name: string) => screen.getByRole<HTMLInputElement>("checkbox", { name });
const rowOf = (runId: string) => screen.getByText(runId).closest("tr") as HTMLElement;
const posts = (api: ReturnType<typeof fakeApi>, path: string) =>
  api.requests.filter((r) => r.method === "POST" && r.path === path).map((r) => (r.body as { ids: string[] }).ids);

describe("DeletedRunsPage", () => {
  test("a local run whose files are gone cannot be restored; Restore selected skips it", async () => {
    const goneLocal: DeletedRun = { ...removed("x"), run_id: "local/exp/x", local: true };
    const { api } = await showPage([goneLocal, { ...onDisk("y"), run_id: "local/exp/y", local: true }, removed("z")]);
    expect(within(rowOf("local/exp/x")).getByRole<HTMLButtonElement>("button", { name: "Restore" }).disabled).toBe(true);
    expect(within(rowOf("local/exp/y")).getByRole<HTMLButtonElement>("button", { name: "Restore" }).disabled).toBe(false);
    await userEvent.click(checkbox("Select all deleted runs"));
    await userEvent.click(screen.getByRole("button", { name: "Restore selected (2)" }));
    await waitFor(() => expect(posts(api, "/runs/restore")).toEqual([["local/exp/y", "grid/exp/z"]]));
  });

  test("removing a local run's files warns that it is the only copy", async () => {
    const confirm = vi.fn(() => false);
    vi.stubGlobal("confirm", confirm);
    await showPage([{ ...onDisk("y"), run_id: "local/exp/y", local: true }]);
    await userEvent.click(within(rowOf("local/exp/y")).getByRole("button", { name: /Remove files now/ }));
    expect(confirm.mock.calls[0]).toEqual([expect.stringContaining("only copy. It cannot be restored afterwards.")]);
  });

  test("a checkbox per row, and one in the header for all, none or some", async () => {
    await showPage([onDisk("a"), onDisk("b"), onDisk("c")]);
    const all = checkbox("Select all deleted runs");
    expect(all.checked).toBe(false);
    expect(all.indeterminate).toBe(false);

    await userEvent.click(checkbox("Select grid/exp/b"));
    expect(all.indeterminate).toBe(true);
    expect(all.checked).toBe(false);

    await userEvent.click(all);
    expect(["a", "b", "c"].map((n) => checkbox(`Select grid/exp/${n}`).checked)).toEqual([true, true, true]);
    expect(checkbox("Unselect all deleted runs").checked).toBe(true);
    expect(checkbox("Unselect all deleted runs").indeterminate).toBe(false);

    await userEvent.click(checkbox("Unselect all deleted runs"));
    expect(["a", "b", "c"].map((n) => checkbox(`Select grid/exp/${n}`).checked)).toEqual([false, false, false]);
  });

  test('"Restore selected (3)" restores the three runs in one request', async () => {
    const { api } = await showPage([onDisk("a"), onDisk("b"), onDisk("c"), onDisk("d")]);
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Restore selected (0)" }).disabled).toBe(true);
    for (const n of ["a", "b", "d"]) await userEvent.click(checkbox(`Select grid/exp/${n}`));

    await userEvent.click(screen.getByRole("button", { name: "Restore selected (3)" }));

    await waitFor(() => expect(screen.queryByText("grid/exp/a")).toBeNull());
    expect(posts(api, "/runs/restore")).toEqual([["grid/exp/a", "grid/exp/b", "grid/exp/d"]]);
    expect(screen.getByText("grid/exp/c")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Restore selected (0)" })).toBeTruthy();
  });

  test('"Remove files of selected (3)…" asks once and removes only the runs whose files are still here', async () => {
    const confirm = vi.fn(() => true);
    vi.stubGlobal("confirm", confirm);
    const { api } = await showPage([onDisk("a"), removed("b"), onDisk("c"), onDisk("d")]);
    await userEvent.click(checkbox("Select all deleted runs"));
    expect(screen.getByRole("button", { name: "Restore selected (4)" })).toBeTruthy();

    await userEvent.click(screen.getByRole("button", { name: "Remove files of selected (3)…" }));

    expect(confirm).toHaveBeenCalledTimes(1);
    expect(confirm).toHaveBeenCalledWith(
      "Remove the files of 3 deleted runs from this computer now? This cannot be undone. Nothing is deleted on grid.",
    );
    await waitFor(() => expect(posts(api, "/runs/purge")).toEqual([["grid/exp/a", "grid/exp/c", "grid/exp/d"]]));
    await waitFor(() => expect(within(rowOf("grid/exp/a")).getByText(/^removed /)).toBeTruthy());
    expect(checkbox("Select grid/exp/a").checked).toBe(false);
  });

  test("nothing is removed when the question is cancelled", async () => {
    vi.stubGlobal("confirm", () => false);
    const { api } = await showPage([onDisk("a"), onDisk("b")]);
    await userEvent.click(checkbox("Select all deleted runs"));
    await userEvent.click(screen.getByRole("button", { name: "Remove files of selected (2)…" }));
    expect(posts(api, "/runs/purge")).toEqual([]);
    expect(checkbox("Unselect all deleted runs").checked).toBe(true);
  });

  test('"Remove files" is disabled when no selected run has files here', async () => {
    await showPage([removed("a"), onDisk("b")]);
    await userEvent.click(checkbox("Select grid/exp/a"));
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Remove files of selected (0)…" }).disabled).toBe(true);
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Restore selected (1)" }).disabled).toBe(false);
  });

  test("the buttons of a row still act on that run alone", async () => {
    vi.stubGlobal("confirm", () => true);
    const { api } = await showPage([onDisk("a"), onDisk("b"), onDisk("c")]);
    await userEvent.click(checkbox("Select grid/exp/c"));

    await userEvent.click(within(rowOf("grid/exp/a")).getByRole("button", { name: "Restore" }));
    await waitFor(() => expect(screen.queryByText("grid/exp/a")).toBeNull());
    await userEvent.click(within(rowOf("grid/exp/b")).getByRole("button", { name: "Remove files now…" }));
    await waitFor(() => expect(within(rowOf("grid/exp/b")).getByText(/^removed /)).toBeTruthy());

    expect(posts(api, "/runs/restore")).toEqual([["grid/exp/a"]]);
    expect(posts(api, "/runs/purge")).toEqual([["grid/exp/b"]]);
    expect(checkbox("Select grid/exp/c").checked).toBe(true);
  });

  test("while a request runs, the buttons are disabled and a line says what is done", async () => {
    vi.stubGlobal("confirm", () => true);
    const { api } = await showPage([onDisk("a"), onDisk("b"), onDisk("c")]);
    let answer = () => {};
    const restoreRoute = api.routes["POST /runs/restore"];
    api.routes["POST /runs/restore"] = (request) =>
      new Promise((resolve) => (answer = () => resolve(restoreRoute(request))));
    await userEvent.click(checkbox("Select all deleted runs"));

    await userEvent.click(screen.getByRole("button", { name: "Restore selected (3)" }));

    expect(await screen.findByText("Restoring 3 runs…")).toBeTruthy();
    const buttons = screen.getAllByRole<HTMLButtonElement>("button");
    expect(buttons.length).toBeGreaterThan(0);
    for (const button of buttons) expect(button.disabled).toBe(true);
    await act(async () => answer());
    await screen.findByText("No deleted runs.");
    expect(screen.queryByText(/Restoring/)).toBeNull();
  });

  test("while files are removed, a line counts the runs", async () => {
    vi.stubGlobal("confirm", () => true);
    const { api } = await showPage([onDisk("a"), onDisk("b"), onDisk("c")]);
    let answer = () => {};
    const purgeRoute = api.routes["POST /runs/purge"];
    api.routes["POST /runs/purge"] = (request) => new Promise((resolve) => (answer = () => resolve(purgeRoute(request))));
    await userEvent.click(checkbox("Select all deleted runs"));
    await userEvent.click(screen.getByRole("button", { name: "Remove files of selected (3)…" }));

    expect(await screen.findByText("Removing the files of 3 runs…")).toBeTruthy();
    await act(async () => answer());
    await waitFor(() => expect(screen.queryByText(/Removing/)).toBeNull());
  });

  test("when a selected run leaves the list, the other selected runs stay selected", async () => {
    const { client, setList } = await showPage([onDisk("a"), onDisk("b"), onDisk("c")]);
    await userEvent.click(checkbox("Select grid/exp/a"));
    await userEvent.click(checkbox("Select grid/exp/b"));

    setList([onDisk("a"), onDisk("c")]);
    await act(() => client.invalidateQueries({ queryKey: queryKeys.deletedRuns }));

    await waitFor(() => expect(screen.queryByText("grid/exp/b")).toBeNull());
    expect(checkbox("Select grid/exp/a").checked).toBe(true);
    expect(screen.getByRole("button", { name: "Restore selected (1)" })).toBeTruthy();
  });

  test("a row's own Restore of a selected run keeps the rest of the selection", async () => {
    const { api } = await showPage([onDisk("a"), onDisk("b"), onDisk("c")]);
    await userEvent.click(checkbox("Select grid/exp/a"));
    await userEvent.click(checkbox("Select grid/exp/c"));

    await userEvent.click(within(rowOf("grid/exp/a")).getByRole("button", { name: "Restore" }));
    await waitFor(() => expect(screen.queryByText("grid/exp/a")).toBeNull());

    expect(checkbox("Select grid/exp/c").checked).toBe(true);
    await userEvent.click(screen.getByRole("button", { name: "Restore selected (1)" }));
    await waitFor(() => expect(posts(api, "/runs/restore")).toEqual([["grid/exp/a"], ["grid/exp/c"]]));
  });

  describe("the install's sources", () => {
    const intro = () => screen.getByText(/Deleted runs are not shown/).textContent ?? "";

    test("the current install: nothing is deleted on its ssh source, which a purged run comes back from", async () => {
      await showPage([removed("a")]);
      await waitFor(() => expect(intro()).toContain("Nothing is ever deleted on grid."));
      expect(intro()).not.toContain("cluster");
      expect(within(rowOf("grid/exp/a")).getByRole("button", { name: "Restore" }).title).toBe(
        "Its files are gone here: it is copied again from grid at the next sync, if it still exists there",
      );
    });

    test("an install with local sources only names no other copy", async () => {
      const { client } = await showPage([{ ...onDisk("y"), run_id: "local/exp/y", local: true }], bareServerInfo());
      await waitFor(() => expect(client.getQueryData(queryKeys.serverInfo)).toBeDefined());
      expect(intro()).not.toContain("Nothing is ever deleted");
      expect(intro()).toContain("Runs trained on this computer have no other copy");
    });
  });
});
