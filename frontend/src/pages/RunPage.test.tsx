// @vitest-environment happy-dom
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { act } from "react";
import { useNavigate } from "react-router-dom";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { queryKeys } from "../api/hooks";
import { DEFAULT_CURVE_VIEW, storedCurveView } from "../lib/curveView";
import { storedSelection } from "../lib/selection";
import { fakeApi, HttpError, offline, type Request, type Routes } from "../test/fakeApi";
import { bareServerInfo, baseRoutes, checkpointGroup, playStatus, runDetail, runRow, serverInfo, settings } from "../test/fixtures";
import { renderAt } from "../test/render";
import { RunPage } from "./RunPage";

const ID = "grid/exp/run-1";
const URL = `/run?id=${encodeURIComponent(ID)}`;
const pages = { "/run": <RunPage />, "/": <p>Runs table</p> };

describe("RunPage", () => {
  test("shows the sweep with its group path", async () => {
    fakeApi({
      ...baseRoutes(),
      "/run": () => ({ ...runDetail(ID, "first run"), sweep: "clf-box" }),
      "/groups": () => [
        { id: 1, name: "push-bonus", description: "", parent_id: null },
        { id: 2, name: "classifier", description: "", parent_id: 1 },
      ],
      "/sweeps": () => [{ name: "clf-box", group_id: 2, description: "" }],
    });
    renderAt(URL, pages);
    expect(await screen.findByText(/sweep: clf-box \(in push-bonus \/ classifier\)/)).toBeTruthy();
  });

  test("opening a run not viewed yet marks it as viewed, once", async () => {
    const api = fakeApi({ ...baseRoutes(), "/run": () => runDetail(ID, "first run"), "PUT /runs/viewed": () => ({}) });
    renderAt(URL, pages);
    await screen.findByRole("heading", { name: /first run/ });
    await vi.waitFor(() =>
      expect(api.requests.filter((r) => r.path === "/runs/viewed").map((r) => r.body)).toEqual([{ ids: [ID], value: true }]),
    );
  });

  test("opening a run already viewed sends nothing", async () => {
    const viewed = runDetail(ID, "first run");
    const api = fakeApi({ ...baseRoutes(), "/run": () => ({ ...viewed, annotations: { ...viewed.annotations, viewed: true } }) });
    renderAt(URL, pages);
    await screen.findByRole("heading", { name: /first run/ });
    await act(() => new Promise((resolve) => setTimeout(resolve, 50))); // time for a request to go out
    expect(api.requests.some((r) => r.path === "/runs/viewed")).toBe(false);
  });

  test("marks a sweep set by hand", async () => {
    fakeApi({ ...baseRoutes(), "/run": () => ({ ...runDetail(ID, "first run"), sweep: "mine", sweep_by_hand: true }) });
    renderAt(URL, pages);
    expect(await screen.findByText(/sweep: mine \(set by hand\)/)).toBeTruthy();
  });

  test("keeps the run on screen when a refetch fails", async () => {
    const api = fakeApi({ ...baseRoutes(), "/run": () => runDetail(ID, "first run") });
    const { client } = renderAt(URL, pages);
    await screen.findByRole("heading", { name: /first run/ });

    api.routes["/run"] = offline;
    await act(() => client.invalidateQueries({ queryKey: queryKeys.run(ID) }));

    expect(await screen.findByText(/Could not refresh: Failed to fetch/)).toBeTruthy();
    expect(screen.getByRole("heading", { name: /first run/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  });

  test("Retry fetches the run again", async () => {
    const api = fakeApi({ ...baseRoutes(), "/run": () => runDetail(ID, "first run") });
    const { client } = renderAt(URL, pages);
    await screen.findByRole("heading", { name: /first run/ });
    api.routes["/run"] = offline;
    await act(() => client.invalidateQueries({ queryKey: queryKeys.run(ID) }));
    await screen.findByText(/Could not refresh/);

    api.routes["/run"] = () => runDetail(ID, "renamed run");
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));

    await screen.findByRole("heading", { name: /renamed run/ });
    expect(screen.queryByText(/Could not refresh/)).toBeNull();
  });

  test('shows "There is no run" when a refetch answers 404', async () => {
    const api = fakeApi({ ...baseRoutes(), "/run": () => runDetail(ID, "first run") });
    const { client } = renderAt(URL, pages);
    await screen.findByRole("heading", { name: /first run/ });

    api.routes["/run"] = () => {
      throw new HttpError(404, `unknown run '${ID}'`);
    };
    await act(() => client.invalidateQueries({ queryKey: queryKeys.run(ID) }));

    expect(await screen.findByText(`There is no run ${ID}.`)).toBeTruthy();
    expect(screen.queryByRole("heading", { name: /first run/ })).toBeNull();
    expect(screen.queryByText(/Could not refresh/)).toBeNull();
  });

  test("the run menu and the project link say project", async () => {
    fakeApi({ ...baseRoutes(), "/run": () => runDetail(ID, "first run") });
    renderAt(URL, pages);
    await screen.findByRole("heading", { name: /first run/ });
    expect(document.querySelector('a[title="The runs of this project"]')).not.toBeNull();
    const menu = await screen.findByRole("button", { name: "⋯" });
    await waitFor(() => expect((menu as HTMLButtonElement).disabled).toBe(false));
    await userEvent.click(menu);
    expect(screen.getByRole("button", { name: /as project baseline/ })).toBeTruthy();
  });

  test("shows the error page when the first load fails", async () => {
    fakeApi({ ...baseRoutes(), "/run": offline });
    renderAt(URL, pages);
    expect(await screen.findByText(/Could not load the run: Failed to fetch/)).toBeTruthy();
    expect(screen.queryByText(/Could not refresh/)).toBeNull();
  });

  test("deleting on the run page removes the run from the stored selection", async () => {
    storedSelection.set(["grid/exp/other", ID]);
    const api = fakeApi({
      ...baseRoutes(),
      "/run": () => runDetail(ID, "first run"),
      "POST /runs/delete": () => [{ run_id: ID, deleted_at: 1, purged_at: null, purge_after: 2, local: false }],
    });
    vi.stubGlobal("confirm", () => true);
    renderAt(URL, pages);
    await screen.findByRole("heading", { name: /first run/ });
    api.routes["/run"] = () => {
      throw new HttpError(404, `no run ${ID}`);
    };

    const menu = await screen.findByRole("button", { name: "⋯" });
    await waitFor(() => expect((menu as HTMLButtonElement).disabled).toBe(false)); // baselines loaded
    await userEvent.click(menu);
    await userEvent.click(screen.getByRole("button", { name: /Delete run/ }));

    await waitFor(() => expect(screen.getByTestId("location").textContent).toBe("/"));
    expect(storedSelection.get()).toEqual(["grid/exp/other"]);
    expect(screen.getByText("Runs table")).toBeTruthy();
    // The page left before the refetch, so the run was not fetched again (it would be a 404).
    const deletedAt = api.requests.findIndex((r) => r.method === "POST" && r.path === "/runs/delete");
    expect(deletedAt).toBeGreaterThan(-1);
    expect(api.requests.slice(deletedAt).some((r) => r.path === "/run")).toBe(false);
    expect(screen.queryByText(/There is no run/)).toBeNull();
  });

  test("the title names the run, told apart from a run of the same name", async () => {
    fakeApi({
      ...baseRoutes(),
      "/run": () => runDetail(ID, "k8"),
      "/runs": () => ({ runs: [runRow(ID, "k8"), runRow("local/exp/run-1", "k8")] }),
    });
    renderAt(URL, pages);
    await screen.findByRole("heading", { name: /k8/ });
    await waitFor(() => expect(document.title).toBe("k8 (grid) · Experiments"));
  });

  test("the run's description is the first line of What this run tests, not under the title", async () => {
    const text = "k = 8, λ = 0.004 (k × λ grid)";
    fakeApi({ ...baseRoutes(), "/run": () => ({ ...runDetail(ID, "first run"), description: text }) });
    renderAt(URL, pages);
    const line = await screen.findByText(text, { exact: false });
    expect(line.textContent).toBe(`${text} · by Claude`);
    expect(line.closest(".config-diff-panel")).not.toBeNull();
    expect(document.querySelectorAll(".run-description")).toHaveLength(1);
  });

  test("no description line when the run has none", async () => {
    fakeApi({ ...baseRoutes(), "/run": () => runDetail(ID, "first run") });
    renderAt(URL, pages);
    await screen.findByRole("heading", { name: /first run/ });
    expect(document.querySelector(".run-description")).toBeNull();
  });

  test("the delete question tells the run apart from a run of the same name", async () => {
    fakeApi({
      ...baseRoutes(),
      "/run": () => runDetail(ID, "k8"),
      "/runs": () => ({ runs: [runRow(ID, "k8"), runRow("local/exp/run-1", "k8")] }),
    });
    const confirm = vi.fn(() => false);
    vi.stubGlobal("confirm", confirm);
    renderAt(URL, pages);
    await waitFor(() => expect(document.title).toBe("k8 (grid) · Experiments"));
    const menu = await screen.findByRole("button", { name: "⋯" });
    await waitFor(() => expect((menu as HTMLButtonElement).disabled).toBe(false));
    await userEvent.click(menu);
    await userEvent.click(screen.getByRole("button", { name: /Delete run/ }));
    expect(confirm.mock.calls[0]).toEqual([expect.stringMatching(/^Delete the run "k8 \(grid\)"\?/)]);
  });

  test("deleting a local run asks a second time with a warning; cancelling it deletes nothing", async () => {
    const api = fakeApi({ ...baseRoutes(), "/run": () => ({ ...runDetail(ID, "k8"), local: true }) });
    const confirm = vi.fn().mockReturnValueOnce(true).mockReturnValueOnce(false);
    vi.stubGlobal("confirm", confirm);
    renderAt(URL, pages);
    const menu = await screen.findByRole("button", { name: "⋯" });
    await waitFor(() => expect((menu as HTMLButtonElement).disabled).toBe(false));
    await userEvent.click(menu);
    await userEvent.click(screen.getByRole("button", { name: /Delete run/ }));
    expect(confirm).toHaveBeenCalledTimes(2);
    expect(confirm.mock.calls[1]).toEqual([expect.stringMatching(/^⚠ The run "k8" was trained on this computer/)]);
    expect(api.requests.some((r) => r.method === "POST" && r.path === "/runs/delete")).toBe(false);
  });

  test('"Open run folder" in the ⋯ menu asks the server to open the run\'s folder', async () => {
    const api = fakeApi({ ...baseRoutes(), "/run": () => runDetail(ID, "k8"), "POST /open-folder": () => ({ path: "/x" }) });
    renderAt(URL, pages);
    const menu = await screen.findByRole("button", { name: "⋯" });
    await waitFor(() => expect((menu as HTMLButtonElement).disabled).toBe(false));
    await userEvent.click(menu);
    await userEvent.click(screen.getByRole("button", { name: "Open run folder" }));
    await waitFor(() =>
      expect(api.requests.filter((r) => r.path === "/open-folder").map((r) => r.body)).toEqual([
        { run_id: ID, what: "run", iteration: null },
      ]),
    );
  });

  test("deleting a cluster run asks once", async () => {
    fakeApi({ ...baseRoutes(), "/run": () => runDetail(ID, "k8") });
    const confirm = vi.fn(() => false);
    vi.stubGlobal("confirm", confirm);
    renderAt(URL, pages);
    const menu = await screen.findByRole("button", { name: "⋯" });
    await waitFor(() => expect((menu as HTMLButtonElement).disabled).toBe(false));
    await userEvent.click(menu);
    await userEvent.click(screen.getByRole("button", { name: /Delete run/ }));
    expect(confirm).toHaveBeenCalledTimes(1);
  });

  test('"Run policy" sits left of "⋯", enabled for a run that can play', async () => {
    fakeApi({ ...baseRoutes(), "/run": () => runDetail(ID, "first run") });
    renderAt(URL, pages);
    const play = await screen.findByRole("button", { name: "Run policy" });
    const menu = screen.getByRole("button", { name: "⋯" });
    expect(play.compareDocumentPosition(menu) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(play.closest(".run-header")).toBe(menu.closest(".run-header"));
    await waitFor(() => expect((play as HTMLButtonElement).disabled).toBe(false));
  });

  test('"Run policy" is not shown when it is switched off', async () => {
    fakeApi({
      ...baseRoutes(),
      "/run": () => runDetail(ID, "first run"),
      "/play/status": () => playStatus({ enabled: false, reason: "Run policy is switched off." }),
    });
    const { client } = renderAt(URL, pages);
    await screen.findByRole("button", { name: "⋯" });
    await waitFor(() => expect(client.getQueryData(queryKeys.playStatus)).toBeDefined());
    expect(screen.queryByRole("button", { name: "Run policy" })).toBeNull();
  });

  test("the experiment name links to the table filtered by that experiment", async () => {
    fakeApi({ ...baseRoutes(), "/run": () => runDetail(ID, "first run") });
    renderAt(URL, pages);
    const link = await screen.findByRole("link", { name: "exp" });
    await userEvent.click(link);
    expect(screen.getByTestId("location").textContent).toBe("/?experiment=exp");
  });

  test("pinned config keys show the run's values as written", async () => {
    fakeApi({
      ...baseRoutes(),
      "/run": () => runDetail(ID, "first run"),
      "/settings": () => ({ ...settings, pinned_config_keys: ["agent.gamma", "env.size", "env.gone"] }),
      "/run/config": () => ({ config: { "agent.gamma": 0.99975, "env.size": 12345.678 } }),
    });
    renderAt(URL, pages);
    const key = await screen.findByText("agent.gamma");
    const values = [...key.closest("tbody")!.querySelectorAll("tr")].map((tr) => tr.children[1].textContent);
    expect(values).toEqual(["0.99975", "12345.678", "(not set)"]);
  });
});

const TAGS = ["Loss/value", "Loss/surrogate", "Policy/mean_noise_std", "Train/mean_reward", "Train/mean_episode_length"];

/** A run with curves; the scalars are empty, so each chart says "No data" (uPlot cannot draw here). */
function runWithCurves(id: string, name: string) {
  return { ...runDetail(id, name), scalar_tags: TAGS };
}

const sectionHeaders = () => [...document.querySelectorAll<HTMLElement>(".curve-section-header")];
const openSections = () => sectionHeaders().filter((b) => b.getAttribute("aria-expanded") === "true").map((b) => b.textContent);
const chartTitles = () => [...document.querySelectorAll(".curve-panel h5")].map((h) => h.textContent);

describe("RunPage curves", () => {
  beforeEach(() => storedCurveView.set(DEFAULT_CURVE_VIEW));

  test("the Overview shows notes and pinned curves on the left, visualizations on the right", async () => {
    const reward_terms = [{ name: "alive", weight: 1, func: "rewards:alive", params: {} }];
    fakeApi({ ...baseRoutes(), "/run": () => ({ ...runDetail(ID, "first run"), reward_terms }) });
    renderAt(URL, pages);
    await screen.findByText("No pinned curves. Pin curves on the Curves tab.");
    const [left, right] = document.querySelectorAll(".overview-column");
    const headings = (el: Element) => within(el as HTMLElement).getAllByRole("heading").map((h) => h.textContent);
    expect(headings(left)).toEqual(["What this run tests", "Notes", "Pinned curves", "Reward terms", "Pinned config keys"]);
    expect(headings(right)).toEqual(["Visualizations (0)"]);
  });

  test("sections with a pinned curve start open", async () => {
    fakeApi({
      ...baseRoutes(),
      "/run": () => runWithCurves(ID, "first run"),
      "/settings": () => ({ ...settings, pinned_curves: ["Policy/mean_noise_std"] }),
    });
    renderAt(`${URL}&tab=curves`, pages);
    await waitFor(() => expect(openSections()).toEqual(["▾ Policy (1)"]));
  });

  test("Expand all and Collapse all", async () => {
    fakeApi({ ...baseRoutes(), "/run": () => runWithCurves(ID, "first run") });
    renderAt(`${URL}&tab=curves`, pages);
    await waitFor(() => expect(openSections()).toEqual(["▾ Train (2)"]));
    await userEvent.click(screen.getByRole("button", { name: "Expand all" }));
    expect(openSections()).toEqual(["▾ Loss (2)", "▾ Policy (1)", "▾ Train (2)"]);
    await userEvent.click(screen.getByRole("button", { name: "Collapse all" }));
    expect(openSections()).toEqual([]);
  });

  test("the filter hides curves that do not match and sections without a match", async () => {
    fakeApi({ ...baseRoutes(), "/run": () => runWithCurves(ID, "first run") });
    renderAt(`${URL}&tab=curves`, pages);
    await userEvent.type(await screen.findByRole("searchbox", { name: "Filter curves" }), "mean EPIS");
    await waitFor(() => expect(chartTitles()).toEqual(["Train/mean_episode_length"]));
    expect(sectionHeaders().map((b) => b.textContent)).toEqual(["▾ Train (1 of 2)"]);

    await userEvent.clear(screen.getByRole("searchbox", { name: "Filter curves" }));
    await userEvent.type(screen.getByRole("searchbox", { name: "Filter curves" }), "nothing like it");
    expect(await screen.findByText("No curves match the filter.")).toBeTruthy();
  });

  test("the curve view is kept when switching tabs and runs", async () => {
    const api = fakeApi({ ...baseRoutes(), "/run": () => runWithCurves(ID, "first run") });
    const { unmount } = renderAt(`${URL}&tab=curves`, pages);
    await userEvent.click(await screen.findByRole("checkbox", { name: "Log y" }));
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "X axis" }), "time");
    await userEvent.click(screen.getByRole("button", { name: "Expand all" }));
    await userEvent.type(screen.getByRole("searchbox", { name: "Filter curves" }), "loss");
    await userEvent.click(screen.getByRole("tab", { name: "Config" }));
    await userEvent.click(screen.getByRole("tab", { name: "Curves" }));
    expect((screen.getByRole("searchbox", { name: "Filter curves" }) as HTMLInputElement).value).toBe("loss");
    unmount();

    api.routes["/run"] = () => runWithCurves("grid/exp/run-2", "second run");
    renderAt(`/run?id=${encodeURIComponent("grid/exp/run-2")}&tab=curves`, pages);
    await screen.findByRole("heading", { name: /second run/ });
    expect((screen.getByRole("checkbox", { name: "Log y" }) as HTMLInputElement).checked).toBe(true);
    expect((screen.getByRole("combobox", { name: "X axis" }) as HTMLSelectElement).value).toBe("time");
    expect((screen.getByRole("searchbox", { name: "Filter curves" }) as HTMLInputElement).value).toBe("loss");
    await userEvent.clear(screen.getByRole("searchbox", { name: "Filter curves" }));
    expect(openSections()).toEqual(["▾ Loss (2)", "▾ Policy (1)", "▾ Train (2)"]);
  });
});

describe("RunPage config tab", () => {
  const config = () => ({ config: { "agent.lr": 0.003, "env.seed": 1 } });
  const toggleNamed = (name: string) => screen.findByRole("checkbox", { name });

  test('"Only differences" filters by the most common values when the run has no baseline', async () => {
    fakeApi({
      ...baseRoutes(),
      "/run": () => runDetail(ID, "first run"),
      "/run/config": config,
      "/run/diff": () => ({ baseline: null, reference: "common", reference_runs: 16, folds: [], sections: [], rows: [{ key: "agent.lr", baseline: 0.001, value: 0.003 }] }),
    });
    renderAt(`${URL}&tab=config`, pages);
    const toggle = (await toggleNamed("Only differences from the most common values")) as HTMLInputElement;
    await waitFor(() => expect(toggle.disabled).toBe(false));
    await userEvent.click(toggle);
    expect(screen.getByText("1 of 2 keys shown")).toBeTruthy();
  });

  test("the toggle is off, with a hint, when there is nothing to compare with", async () => {
    fakeApi({
      ...baseRoutes(),
      "/run": () => runDetail(ID, "first run"),
      "/run/config": config,
      "/run/diff": () => ({ baseline: null, reference: null, reference_runs: 1, folds: [], sections: [], rows: [] }),
    });
    renderAt(`${URL}&tab=config`, pages);
    const toggle = (await toggleNamed("Only differences from baseline")) as HTMLInputElement;
    await waitFor(() => expect(toggle.closest("label")?.title).toBe("This run has no baseline to compare with"));
    expect(toggle.disabled).toBe(true);
  });
});

/** A run with the visualizations of iterations 9999 (the latest) and 7500, and files of its own. */
function runWithCheckpointGroups() {
  return {
    ...runDetail(ID, "first run"),
    visualization_groups: [
      checkpointGroup(9999, ["mode_00.mp4", "mode_01.mp4"], { latest: true }),
      checkpointGroup(7500, ["mode_00.mp4"]),
      checkpointGroup(null, ["mine.mp4"]),
    ],
  };
}

/** A "Back" button, as the browser's. */
function BackButton() {
  const navigate = useNavigate();
  return <button onClick={() => navigate(-1)}>Back</button>;
}

describe("RunPage visualizations", () => {
  const withBack = {
    "/run": (
      <>
        <RunPage />
        <BackButton />
      </>
    ),
  };
  const checkpointSelect = () => screen.getByRole<HTMLSelectElement>("combobox", { name: "Checkpoint" });
  const selectedLabel = () => checkpointSelect().selectedOptions[0].textContent;
  const location = () => screen.getByTestId("location").textContent;
  /** The checkpoint the last play check asked about; null: the newest. */
  const checkedCheckpoint = (requests: Request[]) =>
    requests.filter((r) => r.path === "/play/check").at(-1)?.params.get("checkpoint") ?? null;

  test("the chosen iteration goes into the URL without a history entry and is the Overview's too", async () => {
    fakeApi({ ...baseRoutes(), "/run": runWithCheckpointGroups });
    renderAt(`${URL}&tab=visualizations`, withBack);
    await screen.findByRole("heading", { name: /first run/ });
    expect(selectedLabel()).toBe("Iteration 9999 (latest)");

    await userEvent.selectOptions(checkpointSelect(), "Iteration 7500");
    expect(location()).toBe(`${URL}&tab=visualizations&iter=7500`);
    await userEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(location()).toBe(`${URL}&tab=visualizations&iter=7500`);

    await userEvent.click(screen.getByRole("tab", { name: "Overview" }));
    expect(selectedLabel()).toBe("Iteration 7500");

    await userEvent.selectOptions(checkpointSelect(), "Iteration 9999 (latest)");
    expect(location()).toBe(`${URL}&tab=overview`); // the latest is left out
  });

  test("the iteration in the URL survives a reload; one the run does not have shows the latest", async () => {
    fakeApi({ ...baseRoutes(), "/run": runWithCheckpointGroups });
    const first = renderAt(`${URL}&tab=visualizations&iter=7500`, pages);
    await screen.findByRole("heading", { name: /first run/ });
    expect(selectedLabel()).toBe("Iteration 7500");
    first.unmount();

    const second = renderAt(`${URL}&tab=visualizations&iter=other`, pages);
    await screen.findByRole("heading", { name: /first run/ });
    expect(selectedLabel()).toBe("Other visualizations");
    second.unmount();

    renderAt(`${URL}&tab=visualizations&iter=1234`, pages);
    await screen.findByRole("heading", { name: /first run/ });
    expect(selectedLabel()).toBe("Iteration 9999 (latest)");
  });

  test('"Run policy" plays the newest by default, the chosen group\'s checkpoint, and with "Other visualizations" the newest', async () => {
    const api = fakeApi({ ...baseRoutes(), "/run": runWithCheckpointGroups });
    renderAt(`${URL}&tab=visualizations`, pages);
    await screen.findByRole("button", { name: "Run policy" });
    await waitFor(() => expect(api.requests.some((r) => r.path === "/play/check")).toBe(true));
    expect(checkedCheckpoint(api.requests)).toBeNull(); // the default group: the server plays the newest

    await userEvent.selectOptions(checkpointSelect(), "Iteration 7500");
    await waitFor(() => expect(checkedCheckpoint(api.requests)).toBe("model_7500.pt"));
    const play = screen.getByRole<HTMLButtonElement>("button", { name: "Run policy (iteration 7500)" });
    await waitFor(() => expect(play.disabled).toBe(false));
    api.routes["POST /play/start"] = () => playStatus({ running: true, run_id: ID, checkpoint: "model_7500.pt" });
    await userEvent.click(play);
    await waitFor(() => expect(api.requests.find((r) => r.method === "POST")?.body).toEqual({ run_id: ID, checkpoint: "model_7500.pt" }));

    await userEvent.selectOptions(checkpointSelect(), "Other visualizations");
    await waitFor(() => expect(checkedCheckpoint(api.requests)).toBeNull());
    expect(screen.getByRole("button", { name: "Run policy" })).toBeTruthy();
  });

  test('without visualizations of the newest checkpoint, the first group is shown and "Run policy" plays the newest', async () => {
    const api = fakeApi({
      ...baseRoutes(),
      "/run": () => ({ ...runDetail(ID, "first run"), visualization_groups: [checkpointGroup(7500, ["mode_00.mp4"])] }),
    });
    renderAt(`${URL}&tab=overview`, pages);
    await screen.findByRole("button", { name: "Run policy" });
    await waitFor(() => expect(api.requests.some((r) => r.path === "/play/check")).toBe(true));
    expect(checkedCheckpoint(api.requests)).toBeNull();
    expect(screen.getByRole("heading", { name: /Visualizations \(1\)/ })).toBeTruthy();
  });
});

describe("RunPage: what the install has", () => {
  const LOCAL = "local/exp/run-1";
  const urlOf = (id: string, tab = "overview") => `/run?id=${encodeURIComponent(id)}&tab=${tab}`;
  /** The run page of `id` with these routes, once the install's capabilities have loaded. */
  async function showRun(id: string, routes: Routes, tab?: string) {
    const api = fakeApi({ ...baseRoutes(), "/run": () => runDetail(id, "k8"), ...routes });
    const rendered = renderAt(urlOf(id, tab), pages);
    await screen.findByRole("heading", { name: /k8/ });
    await waitFor(() => expect(rendered.client.getQueryData(queryKeys.serverInfo)).toBeDefined());
    return { ...api, ...rendered };
  }
  async function openMenu() {
    const menu = await screen.findByRole("button", { name: "⋯" });
    await waitFor(() => expect((menu as HTMLButtonElement).disabled).toBe(false));
    await userEvent.click(menu);
  }
  const bare = { "/server/info": () => bareServerInfo("epoch") };

  test("the current install: the ssh run's job log panel is its Slurm log", async () => {
    await showRun(ID, {}, "config");
    expect(await screen.findByRole("heading", { name: "Slurm log" })).toBeTruthy();
  });

  test("the current install's local run has no job log panel", async () => {
    await showRun(LOCAL, {}, "config");
    expect(screen.queryByRole("heading", { name: /log/ })).toBeNull();
  });

  test("an install without a launcher has no job log panel", async () => {
    await showRun(LOCAL, bare, "config");
    expect(screen.queryByRole("heading", { name: /log/ })).toBeNull();
    expect(screen.queryByText(/Slurm/)).toBeNull();
  });

  test("while the capabilities load there is no job log panel; it comes when they arrive", async () => {
    let answer: (info: unknown) => void = () => {};
    fakeApi({ ...baseRoutes(), "/run": () => runDetail(ID, "k8"), "/server/info": () => new Promise((r) => (answer = r)) });
    renderAt(urlOf(ID, "config"), pages);
    await screen.findByRole("heading", { name: /k8/ });
    expect(screen.queryByRole("heading", { name: /Slurm log/ })).toBeNull();
    answer(serverInfo());
    expect(await screen.findByRole("heading", { name: "Slurm log" })).toBeTruthy();
  });

  test("the reward terms panel only for a run that has reward terms", async () => {
    await showRun(ID, {});
    expect(screen.queryByRole("heading", { name: "Reward terms" })).toBeNull();
    expect(screen.queryByText("No reward terms found in the config.")).toBeNull();
  });

  test('"Open run folder" names the ssh source of the copy', async () => {
    await showRun(ID, {});
    await openMenu();
    const open = screen.getByRole("button", { name: "Open run folder" });
    expect(open.title).toMatch(/^Open its copy from grid in the file manager/);
  });

  test('without a desktop "Open run folder" is not offered', async () => {
    await showRun(LOCAL, bare);
    await openMenu();
    expect(screen.getAllByRole("button", { name: /Delete run/ }).length).toBeGreaterThan(0);
    expect(screen.queryByRole("button", { name: "Open run folder" })).toBeNull();
  });

  test("the header names the step in the current install's words", async () => {
    await showRun(ID, {});
    expect(screen.getByText(/, iteration 100 \/ 100/)).toBeTruthy();
  });

  test("the header names the step in the words of another run format", async () => {
    await showRun(LOCAL, bare);
    expect(screen.getByText(/, epoch 100 \/ 100/)).toBeTruthy();
  });

  test("a timed-out run's status names Slurm only for a source whose job system is Slurm", async () => {
    const timedOut = (id: string) => ({ "/run": () => ({ ...runDetail(id, "k8"), status: "timeout" }) });
    const title = () => screen.getByText("timed out").closest("[title]")!.getAttribute("title");
    const { unmount } = await showRun(ID, timedOut(ID));
    expect(title()).toMatch(/^Slurm ended the job at its time limit/);
    unmount();
    await showRun(LOCAL, { ...bare, ...timedOut(LOCAL) });
    expect(title()).toMatch(/^The scheduler ended the job at its time limit/);
  });

  test("deleting an ssh run says nothing is deleted on its source", async () => {
    const confirm = vi.fn((_text: string) => false);
    vi.stubGlobal("confirm", confirm);
    await showRun(ID, {});
    await openMenu();
    await userEvent.click(screen.getByRole("button", { name: /Delete run/ }));
    expect(confirm.mock.calls[0][0]).toMatch(/Nothing is deleted on grid\.$/);
  });

  test("deleting a local run of an install without ssh sources names no other copy", async () => {
    const confirm = vi.fn().mockReturnValueOnce(true).mockReturnValueOnce(false);
    vi.stubGlobal("confirm", confirm);
    await showRun(LOCAL, { ...bare, "/run": () => ({ ...runDetail(LOCAL, "k8"), local: true }) });
    await openMenu();
    await userEvent.click(screen.getByRole("button", { name: /Delete run/ }));
    expect(confirm.mock.calls[0][0]).not.toContain("Nothing is deleted");
    expect(confirm.mock.calls[1][0]).toMatch(/^⚠ The run "k8" was trained on this computer\. Its folder/);
  });
});

