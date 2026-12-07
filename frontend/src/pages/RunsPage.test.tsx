// @vitest-environment happy-dom
import { focusManager } from "@tanstack/react-query";
import { fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { act } from "react";
import { useNavigate } from "react-router-dom";
import { describe, expect, test, vi } from "vitest";
import { queryKeys } from "../api/hooks";
import type { Run } from "../api/types";
import { runsHomeUrl } from "../lib/lastRunsView";
import { storedSelection } from "../lib/selection";
import { fakeApi, HttpError, offline } from "../test/fakeApi";
import { bareServerInfo, baseRoutes, experimentDescription, runRow } from "../test/fixtures";
import { renderAt } from "../test/render";
import { RunsPage } from "./RunsPage";

const pages = { "/": <RunsPage /> };
const runs = () => ({ runs: [runRow("grid/exp/run-1", "first run")] });

describe("RunsPage", () => {
  test("right-click → Show in folder opens the run's folder; it is not a toolbar button", async () => {
    const api = fakeApi({ ...baseRoutes(), "/runs": runs, "POST /open-folder": () => ({ path: "/mirror/exp/run-1" }) });
    renderAt("/?all=1", pages);
    const row = (await screen.findByText("first run")).closest("tr")!;
    expect(screen.queryByRole("button", { name: "Show in folder" })).toBeNull();
    await userEvent.pointer({ keys: "[MouseRight]", target: row });
    const item = within(document.querySelector<HTMLElement>(".context-menu")!).getByRole("button", { name: "Show in folder" });
    await userEvent.click(item);
    await vi.waitFor(() => expect(api.requests.filter((r) => r.path === "/open-folder").map((r) => r.body)).toEqual([
      { run_id: "grid/exp/run-1", what: "run", iteration: null },
    ]));
    expect(document.querySelector(".context-menu")).toBeNull();
  });

  test("right-click on a run of an install without a desktop offers no Show in folder", async () => {
    fakeApi({
      ...baseRoutes(),
      "/runs": () => ({ runs: [runRow("local/exp/run-1", "first run")] }),
      "/server/info": () => bareServerInfo(),
    });
    const { client } = renderAt("/?all=1", pages);
    const row = (await screen.findByText("first run")).closest("tr")!;
    await vi.waitFor(() => expect(client.getQueryData(queryKeys.serverInfo)).toBeDefined());
    await userEvent.pointer({ keys: "[MouseRight]", target: row });
    const menu = within(document.querySelector<HTMLElement>(".context-menu")!);
    expect(menu.getByRole("button", { name: "Hide" })).toBeTruthy();
    expect(menu.queryByRole("button", { name: "Show in folder" })).toBeNull();
  });

  test("Show in folder names the ssh source the run's copy comes from", async () => {
    fakeApi({ ...baseRoutes(), "/runs": runs });
    const { client } = renderAt("/?all=1", pages);
    const row = (await screen.findByText("first run")).closest("tr")!;
    await vi.waitFor(() => expect(client.getQueryData(queryKeys.serverInfo)).toBeDefined());
    await userEvent.pointer({ keys: "[MouseRight]", target: row });
    const item = within(document.querySelector<HTMLElement>(".context-menu")!).getByRole("button", { name: "Show in folder" });
    expect(item.title).toMatch(/^Open its copy from grid in the file manager/);
  });

  test("a dot after the run's name says whether it was viewed; clicking it toggles that", async () => {
    storedSelection.set([]); // the selection outlives a page; start from none
    const viewed = runRow("grid/exp/run-2", "second run");
    viewed.annotations = { ...viewed.annotations, viewed: true };
    const api = fakeApi({
      ...baseRoutes(),
      "/runs": () => ({ runs: [runRow("grid/exp/run-1", "first run"), viewed] }),
      "PUT /runs/viewed": () => ({}),
    });
    renderAt("/?all=1", pages);
    const first = (await screen.findByText("first run")).closest("tr")!;
    const second = screen.getByText("second run").closest("tr")!;
    const firstDot = within(first).getByRole("button", { name: "Not viewed" });
    expect(firstDot.textContent).toBe("●");
    expect(within(second).getByRole("button", { name: "Viewed" }).textContent).toBe("○");
    // Right after the Run column.
    const cells = [...first.querySelectorAll("td")];
    expect(cells.indexOf(firstDot.closest("td")!)).toBe(cells.indexOf(screen.getByText("first run").closest("td")!) + 1);

    await userEvent.click(firstDot);
    await vi.waitFor(() => expect(api.requests.filter((r) => r.path === "/runs/viewed").map((r) => r.body)).toEqual([
      { ids: ["grid/exp/run-1"], value: true },
    ]));
    expect(first.classList.contains("selected")).toBe(false); // the click does not select the row
  });

  test("All | Not viewed | Viewed above the table filter the runs and show their counts", async () => {
    const viewed = runRow("grid/exp/run-2", "second run");
    viewed.annotations = { ...viewed.annotations, viewed: true };
    fakeApi({ ...baseRoutes(), "/runs": () => ({ runs: [runRow("grid/exp/run-1", "first run"), viewed] }) });
    renderAt("/?all=1", pages);
    await screen.findByText("first run");
    const group = within(screen.getByRole("group", { name: "Viewed filter" }));
    expect(group.getByRole("button", { name: "All 2" }).getAttribute("aria-pressed")).toBe("true");
    expect(document.querySelector(".viewed-legend")!.textContent).toMatch(/^The dot after a run's name: ● you have not opened its page yet, ○ you have/);

    await userEvent.click(group.getByRole("button", { name: "● Not viewed 1" }));
    expect(screen.queryByText("second run")).toBeNull();
    expect(screen.getByText("first run")).toBeTruthy();
    expect(screen.getByTestId("location").textContent).toBe("/?all=1&viewed=no");

    await userEvent.click(group.getByRole("button", { name: "○ Viewed 1" }));
    expect(screen.queryByText("first run")).toBeNull();
    expect(screen.getByText("second run")).toBeTruthy();

    await userEvent.click(group.getByRole("button", { name: "All 2" }));
    expect(screen.getByText("first run")).toBeTruthy();
    expect(screen.getByTestId("location").textContent).toBe("/?all=1");
  });

  test("right-click → Mark as viewed / not viewed", async () => {
    const viewed = runRow("grid/exp/run-2", "second run");
    viewed.annotations = { ...viewed.annotations, viewed: true };
    const api = fakeApi({
      ...baseRoutes(),
      "/runs": () => ({ runs: [runRow("grid/exp/run-1", "first run"), viewed] }),
      "PUT /runs/viewed": () => ({}),
    });
    renderAt("/?all=1", pages);
    const first = (await screen.findByText("first run")).closest("tr")!;
    const second = screen.getByText("second run").closest("tr")!;

    await userEvent.pointer({ keys: "[MouseRight]", target: first });
    await userEvent.click(within(document.querySelector<HTMLElement>(".context-menu")!).getByRole("button", { name: "Mark as viewed" }));
    await userEvent.pointer({ keys: "[MouseRight]", target: second });
    await userEvent.click(within(document.querySelector<HTMLElement>(".context-menu")!).getByRole("button", { name: "Mark as not viewed" }));
    await vi.waitFor(() => expect(api.requests.filter((r) => r.path === "/runs/viewed").map((r) => r.body)).toEqual([
      { ids: ["grid/exp/run-1"], value: true },
      { ids: ["grid/exp/run-2"], value: false },
    ]));
    expect(screen.queryByRole("button", { name: "Mark as viewed" })).toBeNull(); // menu only, no toolbar button
  });

  test("the sidebar calls the top-level grouping Projects", async () => {
    fakeApi({ ...baseRoutes(), "/runs": runs });
    renderAt("/?all=1", pages);
    await screen.findByText("first run");
    expect(screen.getByRole("heading", { name: "Projects" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Experiments" })).toBeNull();
  });

  test("keeps the runs on screen when a refetch fails", async () => {
    const api = fakeApi({ ...baseRoutes(), "/runs": runs });
    const { client } = renderAt("/?all=1", pages);
    await screen.findByText("first run");

    api.routes["/runs"] = offline;
    await act(() => client.invalidateQueries({ queryKey: ["runs"] }));

    expect(await screen.findByText(/Could not refresh: Failed to fetch/)).toBeTruthy();
    expect(screen.getByText("first run")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  });

  test("keeps the runs on screen when refetching the settings fails", async () => {
    const api = fakeApi({ ...baseRoutes(), "/runs": runs });
    const { client } = renderAt("/?all=1", pages);
    await screen.findByText("first run");

    api.routes["/settings"] = offline;
    await act(() => client.invalidateQueries({ queryKey: queryKeys.settings }));

    expect(await screen.findByText(/Could not refresh: Failed to fetch/)).toBeTruthy();
    expect(screen.getByText("first run")).toBeTruthy();
  });

  test("a 404 on a refetch of the runs keeps them on screen as a failed refresh", async () => {
    const api = fakeApi({ ...baseRoutes(), "/runs": runs });
    const { client } = renderAt("/?all=1", pages);
    await screen.findByText("first run");

    api.routes["/runs"] = () => {
      throw new HttpError(404, "Not Found");
    };
    await act(() => client.invalidateQueries({ queryKey: ["runs"] }));

    expect(await screen.findByText(/Could not refresh: Not Found/)).toBeTruthy();
    expect(screen.getByText("first run")).toBeTruthy();
  });

  test("shows the error page when the first load fails", async () => {
    fakeApi({ ...baseRoutes(), "/runs": offline });
    renderAt("/", pages);
    expect(await screen.findByText(/Could not load runs: Failed to fetch/)).toBeTruthy();
    expect(screen.queryByText(/Could not refresh/)).toBeNull();
  });

  test("with no runs and no sources, says how to add a source", async () => {
    const sync = { running: false, next_run: "2026-11-20T07:00:00+01:00", sources: [] };
    fakeApi({ ...baseRoutes(), "/sync/status": () => sync });
    renderAt("/", pages);
    expect((await screen.findAllByText(/No sources are configured/)).length).toBeGreaterThan(0);
  });

  test("with no runs and a failed sync, shows the error and Sync now", async () => {
    const source = { source: "grid", kind: "ssh", last_attempt: 1, last_success: null, last_warning: null };
    const sync = { running: false, next_run: "2026-11-20T07:00:00+01:00", sources: [{ ...source, last_error: "ssh: refused" }] };
    fakeApi({ ...baseRoutes(), "/sync/status": () => sync });
    renderAt("/", pages);
    expect(await screen.findByText(/The last sync of grid failed: ssh: refused/)).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "Sync now" }).length).toBeGreaterThan(0);
  });

  test("shows the error page when the settings fail to load", async () => {
    fakeApi({ ...baseRoutes(), "/settings": offline, "/runs": runs });
    renderAt("/", pages);
    expect(await screen.findByText(/Could not load settings: Failed to fetch/)).toBeTruthy();
  });

  test("a URL naming a tag that does not exist says so, with a link to all runs", async () => {
    fakeApi({ ...baseRoutes(), "/runs": runs, "/tags": () => [{ name: "promising", count: 0 }] });
    renderAt("/?tag=renamed&q=k8&status=failed", pages);
    expect(await screen.findByText('The tag "renamed" no longer exists.')).toBeTruthy();
    expect(screen.queryByText("No runs match.")).toBeNull();

    await userEvent.click(screen.getByRole("link", { name: "Show all runs" }));
    expect(screen.getByTestId("location").textContent).toBe("/?q=k8");
  });

  test("a URL naming a group that does not exist says so", async () => {
    fakeApi({ ...baseRoutes(), "/runs": runs });
    renderAt("/?group=9", pages);
    expect(await screen.findByText("The group no longer exists.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Show all runs" })).toBeTruthy();
  });

  test("the sidebar lists the statuses present with counts; clicking filters by them", async () => {
    const row = (id: string, name: string, status: Run["status"]): Run => ({ ...runRow(id, name), status });
    fakeApi({
      ...baseRoutes(),
      "/runs": () => ({
        runs: [row("e/x/1", "one", "failed"), row("e/x/2", "two", "timeout"), row("e/x/3", "three", "finished")],
      }),
    });
    renderAt("/?all=1", pages);
    await screen.findByText("one");
    const status = (label: string) => within(screen.getByRole("navigation")).getByRole("button", { name: new RegExp(`^${label}`) });
    expect(status("failed").textContent).toBe("failed1");
    expect(status("timed out").textContent).toBe("timed out1");
    expect(within(screen.getByRole("navigation")).queryByRole("button", { name: /^running/ })).toBeNull();

    await userEvent.click(status("failed"));
    await userEvent.click(status("timed out"));
    expect(screen.getByTestId("location").textContent).toBe("/?all=1&status=failed&status=timeout");
    expect(status("failed").getAttribute("aria-pressed")).toBe("true");
    expect(screen.queryByText("three")).toBeNull();
    expect(screen.getByText("one")).toBeTruthy();
    expect(screen.getByText("two")).toBeTruthy();

    await userEvent.click(status("failed"));
    expect(screen.getByTestId("location").textContent).toBe("/?all=1&status=timeout");
    expect(screen.queryByText("one")).toBeNull();
  });

  test("with a project selected, the page shows its summary; Regenerate counts its runs", async () => {
    const confirm = vi.fn(() => false);
    vi.stubGlobal("confirm", confirm);
    fakeApi({
      ...baseRoutes(),
      "/runs": () => ({
        runs: [runRow("grid/exp/run-1", "first run"), runRow("local/exp/run-2", "second run"), runRow("grid/other/run-3", "third")],
      }),
      "/experiment_description": () => experimentDescription("exp", { summary: "A grid over k." }),
    });
    renderAt("/?experiment=exp", pages);
    expect(await screen.findByText("A grid over k.")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "exp" })).toBeTruthy();
    await screen.findByText("first run");
    await userEvent.click(screen.getByRole("button", { name: "Regenerate" }));
    expect(confirm).toHaveBeenCalledWith("Rewrite the summary and all 2 run descriptions of the project exp?");
  });

  test("no summary with all projects", async () => {
    const api = fakeApi({ ...baseRoutes(), "/runs": runs });
    renderAt("/?all=1", pages);
    await screen.findByText("first run");
    expect(screen.queryByRole("button", { name: "Regenerate" })).toBeNull();
    expect(api.requests.some((r) => r.path === "/experiment_description")).toBe(false);
  });

  test("a selected sweep shows its name and the description of its newest run in the project", async () => {
    const swept = (id: string, text: string | null, started: string): Run =>
      ({ ...runRow(id, id), sweep: "grid", sweep_description: text, started });
    fakeApi({
      ...baseRoutes(),
      "/runs": () => ({
        runs: [
          swept("grid/a/1", "first idea", "2026-11-24T09:00:00"),
          swept("grid/a/2", "more seeds", "2026-11-24T10:00:00"),
          swept("grid/b/3", "elsewhere", "2026-11-24T08:00:00"),
        ],
      }),
    });
    renderAt("/?experiment=a&sweep=grid", pages);
    await screen.findByText("grid/a/1");
    const info = document.querySelector<HTMLElement>(".sweep-info")!;
    expect(info.querySelector("strong")?.textContent).toBe("grid");
    expect([...info.querySelectorAll(".group-description")].map((e) => e.textContent)).toEqual(["more seeds"]);
  });

  test("a selected sweep without descriptions shows only its name", async () => {
    fakeApi({ ...baseRoutes(), "/runs": () => ({ runs: [{ ...runRow("grid/a/1", "one"), sweep: "grid" }] }) });
    renderAt("/?experiment=a&sweep=grid", pages);
    await screen.findByText("one");
    const info = document.querySelector<HTMLElement>(".sweep-info")!;
    expect(info.querySelector("strong")?.textContent).toBe("grid");
    expect(info.querySelector(".group-description")).toBeNull();
  });

  test("the project, the view filter and the statuses apply together", async () => {
    const row = (id: string, name: string, status: Run["status"], tags: string[]): Run => {
      const r = runRow(id, name);
      return { ...r, status, annotations: { ...r.annotations, tags } };
    };
    fakeApi({
      ...baseRoutes(),
      "/runs": () => ({
        runs: [
          row("grid/a/1", "one", "failed", ["t"]),
          row("grid/a/2", "two", "finished", ["t"]),
          row("grid/a/3", "three", "failed", []),
          row("grid/b/4", "four", "failed", ["t"]),
        ],
      }),
      "/tags": () => [{ name: "t", count: 3 }],
      "/experiment_description": () => experimentDescription("a"),
    });
    renderAt("/?experiment=a&tag=t&status=failed", pages);
    await screen.findByText("one");
    for (const name of ["two", "three", "four"]) expect(screen.queryByText(name)).toBeNull();
    expect(await screen.findByRole("heading", { name: "a" })).toBeTruthy(); // the project's summary

    const nav = within(screen.getByRole("navigation"));
    const project = (name: string) => nav.getByText(name, { selector: ".label" });
    await userEvent.click(project("b"));
    expect(screen.getByTestId("location").textContent).toBe("/?experiment=b&tag=t&status=failed");
    expect(await screen.findByText("four")).toBeTruthy();
    expect(screen.queryByText("one")).toBeNull();
    expect(runsHomeUrl()).toBe("/?experiment=b&tag=t&status=failed");

    await userEvent.click(project("All projects"));
    expect(screen.getByTestId("location").textContent).toBe("/?all=1&tag=t&status=failed");
    expect(screen.getByText("one")).toBeTruthy();
    expect(screen.getByText("four")).toBeTruthy();
  });

  test("a project group shows the runs of the projects in it and below it", async () => {
    fakeApi({
      ...baseRoutes(),
      "/settings": () => ({
        ...(baseRoutes()["/settings"] as () => object)(),
        project_groups: [
          { id: 1, name: "outer", parent: null, projects: ["a"] },
          { id: 2, name: "inner", parent: 1, projects: ["b"] },
        ],
      }),
      "/runs": () => ({ runs: [runRow("grid/a/1", "one"), runRow("grid/b/2", "two"), runRow("grid/c/3", "three")] }),
    });
    renderAt("/?experiment=c", pages);
    await screen.findByText("three");
    const nav = within(screen.getByRole("navigation"));
    await userEvent.click(nav.getByText("outer", { selector: ".label" }));
    expect(screen.getByTestId("location").textContent).toBe("/?pgroup=1");
    expect(await screen.findByText("one")).toBeTruthy();
    expect(screen.getByText("two")).toBeTruthy();
    expect(screen.queryByText("three")).toBeNull();
    expect(nav.getByText("outer", { selector: ".label" }).closest(".sidebar-row")?.classList.contains("active")).toBe(true);
  });

  test("switching projects moves a sweep selection without runs there to the project's newest sweep", async () => {
    const swept = (id: string, name: string, sweep: string | null, started: string): Run =>
      ({ ...runRow(id, name), sweep, started });
    fakeApi({
      ...baseRoutes(),
      "/runs": () => ({
        runs: [
          swept("grid/a/1", "one", "a-sweep", "2026-11-20T10:00:00"),
          swept("grid/b/2", "two", "b-old", "2026-11-19T10:00:00"),
          swept("grid/b/3", "three", "b-new", "2026-11-21T10:00:00"),
          swept("grid/b/4", "four", null, "2026-11-22T10:00:00"),
          swept("grid/c/5", "five", null, "2026-11-22T10:00:00"),
        ],
      }),
      "/experiment_description": () => experimentDescription("a"),
    });
    renderAt("/?experiment=a&sweep=a-sweep&status=finished", pages);
    await screen.findByText("one");
    const nav = within(screen.getByRole("navigation"));
    const project = (name: string) => nav.getByText(name, { selector: ".label" });
    await userEvent.click(project("b"));
    expect(screen.getByTestId("location").textContent).toBe("/?experiment=b&sweep=b-new&status=finished");
    expect(await screen.findByText("three")).toBeTruthy();
    expect(screen.queryByText("two")).toBeNull();

    // No sweep has runs in b and c: it stays; c has no sweep at all, so a sweep becomes all runs.
    await userEvent.click(nav.getByText("No sweep", { selector: ".label" }));
    await userEvent.click(project("c"));
    expect(screen.getByTestId("location").textContent).toBe("/?experiment=c&nosweep=1&status=finished");
    await userEvent.click(project("b"));
    await userEvent.click(nav.getByText("b-old", { selector: ".label" }));
    await userEvent.click(project("c"));
    expect(screen.getByTestId("location").textContent).toBe("/?experiment=c&status=finished");
    // All projects: the sweep has runs there, so it stays.
    await userEvent.click(project("b"));
    await userEvent.click(nav.getByText("b-old", { selector: ".label" }));
    await userEvent.click(project("All projects"));
    expect(screen.getByTestId("location").textContent).toBe("/?all=1&sweep=b-old&status=finished");
  });

  test("inside a project, typing a search does not remove its groups from the sidebar", async () => {
    const r = runRow("grid/exp/run-1", "first run");
    fakeApi({
      ...baseRoutes(),
      "/runs": () => ({ runs: [{ ...r, sweep: "kxl" }] }),
      "/groups": () => [{ id: 1, name: "sweep", description: "", parent_id: null }],
      "/sweeps": () => [{ name: "kxl", group_id: 1, description: "" }],
      "/experiment_description": () => experimentDescription("exp"),
    });
    renderAt("/?experiment=exp", pages);
    await screen.findByText("first run");
    const nav = within(screen.getByRole("navigation"));
    expect(nav.getByText("sweep", { selector: ".label" })).toBeTruthy();
    await userEvent.type(screen.getByRole("searchbox", { name: "Search runs" }), "nothing like it");
    expect(screen.queryByText("first run")).toBeNull();
    expect(nav.getByText("sweep", { selector: ".label" })).toBeTruthy();
  });

  test("at the start no project is chosen: no runs, nothing active, until a project or All projects is picked", async () => {
    const api = fakeApi({ ...baseRoutes(), "/runs": runs });
    renderAt("/", pages);
    expect(await screen.findByText(/Pick a project on the left/)).toBeTruthy();
    expect(screen.queryByText("first run")).toBeNull();
    const nav = within(screen.getByRole("navigation"));
    expect(nav.getByText("exp", { selector: ".label" })).toBeTruthy(); // the projects are listed
    expect(screen.getByRole("navigation").querySelector(".sidebar-row.active")).toBeNull();
    expect(api.requests.some((r) => r.path === "/experiment_description")).toBe(false);

    await userEvent.click(nav.getByText("All projects", { selector: ".label" }));
    expect(screen.getByTestId("location").textContent).toBe("/?all=1");
    expect(await screen.findByText("first run")).toBeTruthy();
  });

  test("an empty project in the URL means none chosen", async () => {
    fakeApi({ ...baseRoutes(), "/runs": runs });
    renderAt("/?experiment=", pages);
    expect(await screen.findByText(/Pick a project on the left/)).toBeTruthy();
    expect(screen.queryByText("first run")).toBeNull();
  });

  test("with no project chosen, a view, a status or a search shows the runs of all projects", async () => {
    fakeApi({ ...baseRoutes(), "/runs": runs });
    const { unmount } = renderAt("/", pages);
    await screen.findByText(/Pick a project on the left/);
    await userEvent.click(within(screen.getByRole("navigation")).getByText("All runs", { selector: ".label" }));
    expect(screen.getByTestId("location").textContent).toBe("/?all=1");
    expect(await screen.findByText("first run")).toBeTruthy();
    unmount();

    renderAt("/", pages);
    await screen.findByText(/Pick a project on the left/);
    await userEvent.type(screen.getByRole("searchbox", { name: "Search runs" }), "first");
    expect(await screen.findByText("first run")).toBeTruthy();
    await userEvent.clear(screen.getByRole("searchbox", { name: "Search runs" }));
    expect(screen.getByText("first run")).toBeTruthy(); // still all projects, not back to the start
  });

  test("an old link with a view filter but no project shows all projects", async () => {
    const r = runRow("grid/exp/run-1", "first run");
    fakeApi({ ...baseRoutes(), "/runs": () => ({ runs: [{ ...r, annotations: { ...r.annotations, favorite: true } }] }) });
    renderAt("/?favorites=1", pages);
    expect(await screen.findByText("first run")).toBeTruthy();
  });

  test("choosing a view filter keeps the project", async () => {
    fakeApi({ ...baseRoutes(), "/runs": runs, "/experiment_description": () => experimentDescription("exp") });
    renderAt("/?experiment=exp&status=finished", pages);
    await screen.findByText("first run");
    await userEvent.click(within(screen.getByRole("navigation")).getByText("★ Favorites", { selector: ".label" }));
    expect(screen.getByTestId("location").textContent).toBe("/?experiment=exp&favorites=1&status=finished");
  });

  test("choosing the filter that is already on adds no history entry", async () => {
    fakeApi({ ...baseRoutes(), "/runs": runs, "/experiment_description": () => experimentDescription("exp") });
    const Back = () => {
      const navigate = useNavigate();
      return <button onClick={() => navigate(-1)}>test-back</button>;
    };
    renderAt("/?experiment=exp", { "/": <><RunsPage /><Back /></> });
    await screen.findByText("first run");
    const favorites = () => within(screen.getByRole("navigation")).getByText("★ Favorites", { selector: ".label" });
    await userEvent.click(favorites());
    await userEvent.click(favorites());
    await userEvent.click(favorites());
    expect(screen.getByTestId("location").textContent).toBe("/?experiment=exp&favorites=1");
    await userEvent.click(screen.getByRole("button", { name: "test-back" }));
    expect(screen.getByTestId("location").textContent).toBe("/?experiment=exp");
  });

  test("the link to all runs after a missing tag keeps the project", async () => {
    fakeApi({ ...baseRoutes(), "/runs": runs, "/experiment_description": () => experimentDescription("exp") });
    renderAt("/?experiment=exp&tag=gone&status=failed", pages);
    expect(await screen.findByText('The tag "gone" no longer exists.')).toBeTruthy();
    await userEvent.click(screen.getByRole("link", { name: "Show all runs" }));
    expect(screen.getByTestId("location").textContent).toBe("/?experiment=exp");
  });

  test("the search field is labelled", async () => {
    fakeApi({ ...baseRoutes(), "/runs": runs });
    renderAt("/?all=1", pages);
    expect(await screen.findByRole("searchbox", { name: "Search runs" })).toBeTruthy();
  });

  test("the page title is the app's name, and the table's URL is remembered for the links back", async () => {
    fakeApi({ ...baseRoutes(), "/runs": runs });
    document.title = "something else";
    renderAt("/?experiment=exp&sort=started%3Aasc", pages);
    await screen.findByText("first run");
    expect(document.title).toBe("Experiments");
    expect(runsHomeUrl()).toBe("/?experiment=exp&sort=started%3Aasc");
  });

  test("the Source and Project columns show when the runs differ in them, after the sidebar filter and before the search", async () => {
    const row = (id: string, name: string, annotations: Partial<Run["annotations"]> = {}): Run => {
      const r = runRow(id, name);
      return { ...r, annotations: { ...r.annotations, ...annotations } };
    };
    fakeApi({
      ...baseRoutes(),
      "/runs": () => ({
        runs: [
          row("grid/exp_a/1", "one", { tags: ["t"] }),
          row("local/exp_a/2", "two"),
          row("grid/exp_b/3", "three", { hidden: true, tags: ["t"] }),
        ],
      }),
    });
    const headers = () => screen.getAllByRole("columnheader").map((th) => th.textContent);
    const { unmount } = renderAt("/?all=1", pages);
    await screen.findByText("one");
    expect(headers()).toContain("Source");
    expect(headers()).not.toContain("Project");

    await userEvent.type(screen.getByRole("searchbox", { name: "Search runs" }), "two");
    expect(screen.queryByText("one")).toBeNull();
    expect(headers()).toContain("Source");

    await userEvent.click(screen.getByRole("checkbox", { name: "Show hidden" }));
    expect(headers()).toContain("Project");
    unmount();

    renderAt("/?tag=t&hidden=1", pages);
    await screen.findByText("one");
    expect(headers()).not.toContain("Source");
    expect(headers()).toContain("Project");
  });
  describe("sweep actions", () => {
    const hand = (id: string, name: string): Run => ({ ...runRow(id, name), sweep: "old-grid", sweep_by_hand: true });
    const job = (id: string, name: string): Run => ({ ...runRow(id, name), sweep: "job-grid" });
    const menuFor = async (rows: Run[], names: string[]) => {
      storedSelection.set([]); // the selection outlives a page; start from none
      const api = fakeApi({ ...baseRoutes(), "/runs": () => ({ runs: rows }), "POST /runs/sweep": () => ({}) });
      renderAt("/?all=1", pages);
      for (const n of names) await userEvent.click(within((await screen.findByText(n)).closest("tr")!).getByRole("checkbox"));
      expect(screen.getByText(`${names.length} selected`)).toBeTruthy();
      await userEvent.pointer({ keys: "[MouseRight]", target: (await screen.findByText(names[0])).closest("tr")! });
      return { api, menu: within(document.querySelector<HTMLElement>(".context-menu")!) };
    };

    test("Set sweep… is disabled with a run that has a job sweep", async () => {
      const { menu } = await menuFor([hand("grid/e/1", "one"), job("grid/e/2", "two")], ["one", "two"]);
      const item = menu.getByRole("button", { name: /^Set sweep…/ }) as HTMLButtonElement;
      expect(item.disabled).toBe(true);
      expect(item.title).toBe("Some selected runs have a sweep from their job.");
      expect(menu.queryByRole("button", { name: "Clear sweep" })).toBeNull();
    });

    test("Set sweep… posts the name for runs without a job sweep", async () => {
      const { api, menu } = await menuFor([runRow("grid/e/1", "one"), hand("grid/e/2", "two")], ["one", "two"]);
      await userEvent.click(menu.getByRole("button", { name: /^Set sweep…/ }));
      await userEvent.type(menu.getByRole("textbox"), "gait-kxl-grid{Enter}");
      await vi.waitFor(() =>
        expect(api.requests.filter((r) => r.path === "/runs/sweep").map((r) => r.body)).toEqual([
          { ids: ["grid/e/1", "grid/e/2"], sweep: "gait-kxl-grid" },
        ]),
      );
    });

    test("Set sweep… suggests the sweeps of all runs", async () => {
      const { menu } = await menuFor([runRow("grid/e/1", "one"), job("grid/e/2", "two")], ["one"]);
      await userEvent.click(menu.getByRole("button", { name: /^Set sweep…/ }));
      await userEvent.type(menu.getByRole("textbox"), "grid");
      expect(menu.getAllByRole("option").map((o) => o.textContent)).toEqual(["job-grid"]);
    });

    test("Clear sweep shows only when every selected run has a hand-set sweep, and posts null", async () => {
      const { api, menu } = await menuFor([hand("grid/e/1", "one"), hand("grid/e/2", "two")], ["one", "two"]);
      await userEvent.click(menu.getByRole("button", { name: "Clear sweep" }));
      await vi.waitFor(() =>
        expect(api.requests.filter((r) => r.path === "/runs/sweep").map((r) => r.body)).toEqual([
          { ids: ["grid/e/1", "grid/e/2"], sweep: null },
        ]),
      );
    });

    test("Clear sweep is not offered when a selected run has no hand-set sweep", async () => {
      const { menu } = await menuFor([hand("grid/e/1", "one"), runRow("grid/e/2", "two")], ["one", "two"]);
      expect(menu.queryByRole("button", { name: "Clear sweep" })).toBeNull();
    });
  });

  describe("info boxes", () => {
    const groups = () => [
      { id: 1, name: "push-bonus", description: "", parent_id: null },
      { id: 2, name: "classifier", description: "Which classifier works best", parent_id: 1 },
    ];

    test("a selected group shows its path and description", async () => {
      fakeApi({
        ...baseRoutes(),
        "/runs": () => ({ runs: [{ ...runRow("grid/exp/run-1", "first run"), sweep: "clf-box" }] }),
        "/groups": groups,
        "/sweeps": () => [{ name: "clf-box", group_id: 2, description: "" }],
      });
      renderAt("/?all=1&group=2", pages);
      await screen.findByText("first run");
      const info = document.querySelector<HTMLElement>(".group-info")!;
      expect(info.querySelector("strong")?.textContent).toBe("push-bonus / classifier");
      expect(info.textContent).toContain("Which classifier works best");
    });

    test("a selected sweep shows its group path, the job texts and its dashboard description", async () => {
      fakeApi({
        ...baseRoutes(),
        "/runs": () => ({ runs: [{ ...runRow("grid/a/1", "one"), sweep: "clf-box", sweep_description: "job text" }] }),
        "/groups": groups,
        "/sweeps": () => [{ name: "clf-box", group_id: 2, description: "my note" }],
      });
      renderAt("/?experiment=a&sweep=clf-box", pages);
      await screen.findByText("one");
      await vi.waitFor(() => expect(document.querySelector(".sweep-info .muted")).not.toBeNull());
      const info = document.querySelector<HTMLElement>(".sweep-info")!;
      expect(info.querySelector(".muted")?.textContent).toBe("push-bonus / classifier / ");
      expect(info.querySelector("strong")?.textContent).toBe("clf-box");
      expect([...info.querySelectorAll(".group-description")].map((e) => e.textContent)).toEqual(["job text", "my note"]);
    });

    describe("takeaway", () => {
      const routes = (takeaway: string) => ({
        ...baseRoutes(),
        "/runs": () => ({ runs: [{ ...runRow("grid/a/1", "one"), sweep: "grid" }] }),
        "/sweeps": () => [{ name: "grid", group_id: null, description: "", takeaway }],
        "PATCH /sweeps": () => ({ name: "grid", group_id: null, description: "", takeaway: "- a" }),
      });

      test("a selected sweep shows its takeaway as Markdown", async () => {
        fakeApi(routes("- **k=8** works"));
        renderAt("/?experiment=a&sweep=grid", pages);
        await screen.findByText("one");
        const info = document.querySelector<HTMLElement>(".sweep-info")!;
        await vi.waitFor(() => expect(info.querySelector("li strong")?.textContent).toBe("k=8"));
        expect(within(info).getByRole("button", { name: "Edit" })).toBeTruthy();
      });

      test("a sweep without a takeaway offers to add one; Save sends the text", async () => {
        const api = fakeApi(routes(""));
        renderAt("/?experiment=a&sweep=grid", pages);
        await screen.findByText("one");
        await userEvent.click(screen.getByRole("button", { name: "Add takeaway" }));
        await userEvent.type(screen.getByRole("textbox", { name: "Takeaway" }), "- a");
        await userEvent.click(screen.getByRole("button", { name: "Save" }));
        await vi.waitFor(() => expect(screen.queryByRole("textbox", { name: "Takeaway" })).toBeNull());
        const patches = api.requests.filter((r) => r.method === "PATCH" && r.path === "/sweeps");
        expect(patches.map((r) => r.body)).toEqual([{ name: "grid", takeaway: "- a" }]);
      });

      test("switching to another sweep while editing drops the draft instead of saving it there", async () => {
        const api = fakeApi({
          ...baseRoutes(),
          "/runs": () => ({ runs: [{ ...runRow("grid/a/1", "one"), sweep: "grid" }, { ...runRow("grid/a/2", "two"), sweep: "other" }] }),
          "/sweeps": () => [
            { name: "grid", group_id: null, description: "", takeaway: "grid text" },
            { name: "other", group_id: null, description: "", takeaway: "other text" },
          ],
        });
        renderAt("/?experiment=a&sweep=grid", pages);
        await screen.findByText("one");
        await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
        await userEvent.type(screen.getByRole("textbox", { name: "Takeaway" }), " EDITED");
        const sidebar = document.querySelector<HTMLElement>(".sidebar")!;
        await userEvent.click(within(sidebar).getByText("other"));
        await screen.findByText("two");
        expect(screen.queryByRole("textbox", { name: "Takeaway" })).toBeNull();
        expect(await screen.findByText("other text")).toBeTruthy();
        expect(api.requests.some((r) => r.method === "PATCH")).toBe(false);
      });

      test("Edit starts from the stored takeaway, also when it changed since the page loaded", async () => {
        let stored = "old";
        fakeApi({ ...routes(""), "/sweeps": () => [{ name: "grid", group_id: null, description: "", takeaway: stored }] });
        renderAt("/?experiment=a&sweep=grid", pages);
        await screen.findByText("one");
        await screen.findByText("old");
        stored = "written by Claude";
        await userEvent.click(screen.getByRole("button", { name: "Edit" }));
        await vi.waitFor(() =>
          expect((screen.getByRole("textbox", { name: "Takeaway" }) as HTMLTextAreaElement).value).toBe("written by Claude"),
        );
      });

      test("coming back to the window shows a takeaway written meanwhile", async () => {
        let stored = "old";
        fakeApi({ ...routes(""), "/sweeps": () => [{ name: "grid", group_id: null, description: "", takeaway: stored }] });
        renderAt("/?experiment=a&sweep=grid", pages);
        await screen.findByText("old");
        stored = "written by Claude";
        act(() => focusManager.setFocused(false));
        act(() => focusManager.setFocused(true));
        expect(await screen.findByText("written by Claude")).toBeTruthy();
        act(() => focusManager.setFocused(undefined));
      });

      test("Cancel leaves the takeaway as it was", async () => {
        const api = fakeApi(routes("kept"));
        renderAt("/?experiment=a&sweep=grid", pages);
        await screen.findByText("one");
        await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
        const box = screen.getByRole("textbox", { name: "Takeaway" });
        expect((box as HTMLTextAreaElement).value).toBe("kept");
        await userEvent.type(box, " changed");
        await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
        expect(screen.queryByRole("textbox", { name: "Takeaway" })).toBeNull();
        expect(await screen.findByText("kept")).toBeTruthy();
        expect(api.requests.some((r) => r.method === "PATCH")).toBe(false);
      });
    });

    test("several selected items show their runs together and an info box", async () => {
      fakeApi({
        ...baseRoutes(),
        "/runs": () => ({
          runs: [
            { ...runRow("grid/p/1", "in sweep a"), sweep: "a" },
            { ...runRow("grid/p/2", "in the group"), sweep: "clf-box" },
            { ...runRow("grid/p/3", "elsewhere"), sweep: "other" },
          ],
        }),
        "/groups": groups,
        "/sweeps": () => [{ name: "clf-box", group_id: 2, description: "" }],
      });
      renderAt("/?experiment=p&sweep=a&group=2", pages);
      await screen.findByText("in sweep a");
      expect(screen.getByText("in the group")).toBeTruthy();
      expect(screen.queryByText("elsewhere")).toBeNull();
      const info = document.querySelector<HTMLElement>(".tree-info")!;
      expect(info.textContent).toContain("2 selected");
      expect(info.textContent).toContain("a");
      expect(info.textContent).toContain("push-bonus / classifier");
      expect(info.textContent).not.toContain("Which classifier works best");
    });

    test("the info box does not call a group gone while the groups are still loading", async () => {
      fakeApi({
        ...baseRoutes(),
        "/runs": () => ({ runs: [{ ...runRow("grid/p/1", "in sweep a"), sweep: "a" }] }),
        "/groups": () => new Promise(() => {}), // never answers
        "/sweeps": () => [],
      });
      renderAt("/?experiment=p&sweep=a&group=2", pages);
      await screen.findByText("in sweep a");
      await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
      const info = document.querySelector<HTMLElement>(".tree-info")!;
      expect(info.textContent).toContain("2 selected");
      expect(info.textContent).not.toContain("no longer exists");
    });

    test("two Ctrl+clicks in the sidebar before a re-render both reach the URL", async () => {
      fakeApi({
        ...baseRoutes(),
        "/runs": () => ({
          runs: [
            { ...runRow("grid/p/1", "in a"), sweep: "a" },
            { ...runRow("grid/p/2", "in b"), sweep: "b" },
            { ...runRow("grid/p/3", "in c"), sweep: "c" },
          ],
        }),
        "/groups": groups,
        "/sweeps": () => [],
      });
      renderAt("/?experiment=p&sweep=a", pages);
      await screen.findByText("in a");
      const label = (name: string) =>
        within(screen.getByRole("navigation")).getByText(name, { selector: ".label" }).closest("button")!;
      const b = await vi.waitFor(() => label("b"));
      const c = label("c");
      act(() => {
        fireEvent.click(b, { ctrlKey: true });
        fireEvent.click(c, { ctrlKey: true });
      });
      expect(screen.getByTestId("location").textContent).toBe("/?experiment=p&sweep=a&sweep=b&sweep=c");
    });

    test("a deleted group in the selection is listed as (no longer exists)", async () => {
      fakeApi({
        ...baseRoutes(),
        "/runs": () => ({ runs: [{ ...runRow("grid/p/1", "in sweep a"), sweep: "a" }] }),
        "/groups": groups,
        "/sweeps": () => [],
      });
      renderAt("/?experiment=p&sweep=a&group=9&nosweep=1", pages);
      await screen.findByText("in sweep a");
      await vi.waitFor(() => expect(document.querySelector(".tree-info")?.textContent).toContain("(no longer exists)"));
      const info = document.querySelector<HTMLElement>(".tree-info")!;
      expect(info.textContent).toContain("3 selected");
      expect(info.textContent).toContain("No sweep");
    });
  });
});
