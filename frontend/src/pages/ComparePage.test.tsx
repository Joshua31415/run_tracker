// @vitest-environment happy-dom
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { act } from "react";
import { useNavigate } from "react-router-dom";
import type uPlot from "uplot";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { queryKeys } from "../api/hooks";
import { MISSING, type RunDetail } from "../api/types";
import { fakeApi, offline, type Request } from "../test/fakeApi";
import { bareServerInfo, baseRoutes, checkpointGroup, runDetail, runRow, serverInfo, settings } from "../test/fixtures";
import { renderAt } from "../test/render";
import { DEFAULT_CURVE_VIEW, storedCurveView } from "../lib/curveView";
import { rememberRunsView } from "../lib/lastRunsView";
import { compareUrl } from "../lib/selection";
import { ComparePage } from "./ComparePage";
import { RunPage } from "./RunPage";

/** uPlot cannot draw in happy-dom: a stand-in that keeps the options and data of each chart
 * that is on the page. */
const charts = vi.hoisted(() => new Set<{ opts: uPlot.Options; data: uPlot.AlignedData }>());
vi.mock("uplot", async (importOriginal) => {
  const real = (await importOriginal<{ default: typeof uPlot }>()).default;
  class FakeChart {
    static join = real.join;
    opts: uPlot.Options;
    data: uPlot.AlignedData;
    series: uPlot.Series[];
    root = document.createElement("div");
    over = document.createElement("div");
    scales = { x: {} };
    constructor(opts: uPlot.Options, data: uPlot.AlignedData) {
      this.opts = opts;
      this.data = data;
      this.series = opts.series;
      charts.add(this);
    }
    setData(data: uPlot.AlignedData) {
      this.data = data;
    }
    setScale() {}
    setCursor() {}
    setSelect() {}
    setSize() {}
    destroy() {
      charts.delete(this);
    }
  }
  return { default: FakeChart };
});

const A = "grid/exp/run-a";
const B = "grid/exp/run-b";
const pages = { "/compare": <ComparePage /> };
const run = ({ params }: Request) => {
  const id = params.get("id")!;
  return runDetail(id, id === A ? "run alpha" : "run beta");
};

describe("ComparePage", () => {
  test("keeps the runs on screen when a refetch fails", async () => {
    const api = fakeApi({ ...baseRoutes(), "/run": run });
    const { client } = renderAt(compareUrl([A, B]), pages);
    await screen.findByRole("link", { name: "run alpha" });

    api.routes["/run"] = offline;
    await act(() => client.invalidateQueries({ queryKey: ["run"] }));

    expect(await screen.findByText(/Could not refresh: Failed to fetch/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "run alpha" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "run beta" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  });

  test("shows the error page when the first load fails", async () => {
    fakeApi({ ...baseRoutes(), "/run": offline });
    renderAt(compareUrl([A, B]), pages);
    expect(await screen.findByText(/Could not load the runs: Failed to fetch/)).toBeTruthy();
    expect(screen.queryByText(/Could not refresh/)).toBeNull();
  });

  test("the title counts the runs", async () => {
    fakeApi({ ...baseRoutes(), "/run": run });
    renderAt(compareUrl([A, B]), pages);
    await screen.findByRole("link", { name: "run alpha" });
    await waitFor(() => expect(document.title).toBe("Compare (2) · Experiments"));
  });

  test("with fewer than two runs, it says to select them in the table, linked to the table as last shown", async () => {
    fakeApi({ ...baseRoutes(), "/run": run });
    rememberRunsView("?tag=x");
    renderAt(compareUrl([A]), pages);
    expect(await screen.findByText(/Select two or more runs/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Back to runs" }).getAttribute("href")).toBe("/?tag=x");
  });

  test("same-named runs from two sources are told apart in the header, the diff's column heads and the video captions", async () => {
    const LOCAL = "local/exp/run-a";
    fakeApi({
      ...baseRoutes(),
      "/run": ({ params }: Request) => withVisualizations(runDetail(params.get("id")!, "gait-base-k1"), ["mode_00.mp4"]),
      "/compare/diff": () => ({ folds: [], sections: [], rows: [{ key: "agent.lr", values: { [A]: 0.001, [LOCAL]: 0.003 } }] }),
    });
    renderAt(compareUrl([A, LOCAL]), pages);
    expect(await screen.findByRole("link", { name: "gait-base-k1 (grid)" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "gait-base-k1 (local)" })).toBeTruthy();
    await waitFor(() =>
      expect(screen.getAllByRole("columnheader").map((th) => th.textContent)).toEqual([
        "Key",
        "gait-base-k1 (grid)",
        "gait-base-k1 (local)",
      ]),
    );
    const captions = [...document.querySelectorAll(".compare-visualizations > figure > figcaption")].map((c) => c.textContent);
    expect(captions).toEqual(["gait-base-k1 (grid)", "gait-base-k1 (local)"]);
  });

  test("config differences: a section only some runs have is one row listing each run's sections", async () => {
    const B2 = "grid/exp/run-b";
    fakeApi({
      ...baseRoutes(),
      "/run": ({ params }: Request) => runDetail(params.get("id")!, params.get("id")!.split("/")[2]),
      "/compare/diff": () => ({
        folds: [{ key: "obs.mode", values: { [A]: ["keypoint_pos"], [B2]: ["joint_pos"] } }],
        sections: [{ key: "agent.oc", values: { [A]: false, [B2]: true } }],
        rows: [
          { key: "agent.lr", values: { [A]: 1, [B2]: 2 } },
          { key: "agent.oc.ratio", values: { [A]: null, [B2]: 0.9 } },
          { key: "obs.mode.joint_pos.clip", values: { [A]: MISSING, [B2]: 1 }, subtree: "obs.mode.joint_pos" },
          { key: "obs.mode.keypoint_pos.clip", values: { [A]: 1, [B2]: MISSING }, subtree: "obs.mode.keypoint_pos" },
        ],
      }),
    });
    renderAt(compareUrl([A, B2]), pages);
    const fold = (await screen.findByTitle("obs.mode")).closest("tr")!;
    const cells = [...fold.querySelectorAll("td")].slice(1);
    expect(cells.map((td) => td.textContent)).toEqual(["keypoint_pos", "joint_pos"]);
    expect(cells.map((td) => td.className)).toEqual(["", "differs"]);
    expect(screen.queryByTitle("obs.mode.joint_pos.clip")).toBeNull();
    expect(screen.getByTitle("agent.lr").textContent).toBe("lr");
    const section = screen.getByTitle("agent.oc").closest("tr")!;
    expect([...section.querySelectorAll("td")].map((td) => td.textContent)).toEqual(["▸oc1 key", "Not used", "Used"]);
  });
});

const MODES = ["mode_00.mp4", "mode_01.mp4", "mode_02.mp4", "mode_03.mp4"];

/** The run with `names` as the visualizations of its latest checkpoint (none: none at all). */
function withVisualizations(detail: RunDetail, names: string[]): RunDetail {
  const groups = names.length === 0 ? [] : [checkpointGroup(9999, names, { latest: true })];
  return { ...detail, visualization_groups: groups, visualization_count: names.length };
}

/** The runs with visualizations: alpha has four modes, beta the first two and play.mp4. */
const runWithVisualizations = (request: Request) => {
  const detail = run(request);
  return withVisualizations(detail, detail.run_id === A ? MODES : ["mode_00.mp4", "mode_01.mp4", "play.mp4"]);
};

const visualizationSelect = (name: string) => screen.getByRole<HTMLSelectElement>("combobox", { name });
const shownVisualization = (runName: string) => visualizationSelect(`Visualization of ${runName}`).value;
const location = () => screen.getByTestId("location").textContent;

describe("ComparePage visualizations", () => {
  test("→ and ← step every run's video before any video or button was clicked", async () => {
    fakeApi({ ...baseRoutes(), "/run": runWithVisualizations });
    renderAt(compareUrl([A, B]), pages);
    await screen.findByRole("combobox", { name: "Visualization for all runs" });
    const times = () => [...document.querySelectorAll("video")].map((v) => v.currentTime);
    expect(times()).toEqual([0, 0]);
    await userEvent.keyboard("{ArrowRight}");
    expect(times()).toEqual([0.03, 0.03]); // the middle of the second frame, 1/50 s frames
    await userEvent.keyboard("{ArrowLeft}");
    expect(times()).toEqual([0.01, 0.01]);
  });

  test('"Visualization for all runs" lists the names at least two runs have; a choice shows it for every run and goes into the URL', async () => {
    fakeApi({ ...baseRoutes(), "/run": runWithVisualizations });
    renderAt(compareUrl([A, B]), pages);
    const common = await screen.findByRole<HTMLSelectElement>("combobox", { name: "Visualization for all runs" });
    expect(within(common).getAllByRole("option").map((o) => o.textContent)).toEqual([
      "— each its own —",
      "mode_00.mp4",
      "mode_01.mp4",
    ]);
    expect(common.value).toBe("");
    expect([shownVisualization("run alpha"), shownVisualization("run beta")]).toEqual(["mode_00.mp4", "mode_00.mp4"]);

    await userEvent.selectOptions(common, "mode_01.mp4");
    expect(location()).toBe(`${compareUrl([A, B])}&visualization=mode_01.mp4`);
    expect([shownVisualization("run alpha"), shownVisualization("run beta")]).toEqual(["mode_01.mp4", "mode_01.mp4"]);
    expect(common.value).toBe("mode_01.mp4");
  });

  test("a run's own choice overrides for that run, until the choice for all runs changes", async () => {
    fakeApi({ ...baseRoutes(), "/run": runWithVisualizations });
    renderAt(`${compareUrl([A, B])}&visualization=mode_01.mp4`, pages);
    await screen.findByRole("combobox", { name: "Visualization for all runs" });
    expect([shownVisualization("run alpha"), shownVisualization("run beta")]).toEqual(["mode_01.mp4", "mode_01.mp4"]);

    await userEvent.selectOptions(visualizationSelect("Visualization of run alpha"), "mode_03.mp4");
    expect([shownVisualization("run alpha"), shownVisualization("run beta")]).toEqual(["mode_03.mp4", "mode_01.mp4"]);
    expect(visualizationSelect("Visualization for all runs").value).toBe("");
    expect(location()).toBe(compareUrl([A, B]));

    await userEvent.selectOptions(visualizationSelect("Visualization for all runs"), "mode_00.mp4");
    expect([shownVisualization("run alpha"), shownVisualization("run beta")]).toEqual(["mode_00.mp4", "mode_00.mp4"]);
  });

  test("a visualization in the URL that not every run has: the runs that have it show it, the others their own", async () => {
    fakeApi({ ...baseRoutes(), "/run": runWithVisualizations });
    renderAt(`${compareUrl([A, B])}&visualization=mode_03.mp4`, pages);
    const common = await screen.findByRole<HTMLSelectElement>("combobox", { name: "Visualization for all runs" });
    expect([shownVisualization("run alpha"), shownVisualization("run beta")]).toEqual(["mode_03.mp4", "mode_00.mp4"]);
    expect(common.value).toBe("");
  });

  test("a run without visualizations does not turn the choice for all runs off; it shows none", async () => {
    const C = "local/exp/run-c";
    const EIGHT = Array.from({ length: 8 }, (_, i) => `mode_0${i}.mp4`);
    fakeApi({
      ...baseRoutes(),
      "/run": (request: Request) => {
        const id = request.params.get("id")!;
        return withVisualizations(runDetail(id, id.split("/")[2]), id === C ? [] : EIGHT);
      },
    });
    renderAt(compareUrl([A, B, C]), pages);
    const common = await screen.findByRole<HTMLSelectElement>("combobox", { name: "Visualization for all runs" });
    expect(common.disabled).toBe(false);
    expect(within(common).getAllByRole("option").map((o) => o.textContent)).toEqual(["— each its own —", ...EIGHT]);

    await userEvent.selectOptions(common, "mode_05.mp4");
    expect([shownVisualization("run-a"), shownVisualization("run-b")]).toEqual(["mode_05.mp4", "mode_05.mp4"]);
    const third = [...document.querySelectorAll(".compare-visualizations > figure")][2];
    expect(within(third as HTMLElement).getByText("no visualizations yet")).toBeTruthy();
  });

  test("a run that lacks the visualization for all runs picks its own without clearing it for the others", async () => {
    fakeApi({ ...baseRoutes(), "/run": runWithVisualizations });
    renderAt(`${compareUrl([A, B])}&visualization=mode_03.mp4`, pages);
    await screen.findByRole("combobox", { name: "Visualization for all runs" });
    expect([shownVisualization("run alpha"), shownVisualization("run beta")]).toEqual(["mode_03.mp4", "mode_00.mp4"]);

    await userEvent.selectOptions(visualizationSelect("Visualization of run beta"), "play.mp4");
    expect([shownVisualization("run alpha"), shownVisualization("run beta")]).toEqual(["mode_03.mp4", "play.mp4"]);
    expect(location()).toBe(`${compareUrl([A, B])}&visualization=mode_03.mp4`);
  });

  test("runs without a name in common: the choice for all runs is off", async () => {
    fakeApi({
      ...baseRoutes(),
      "/run": (request: Request) => withVisualizations(run(request), request.params.get("id") === A ? MODES : ["play.mp4"]),
    });
    renderAt(compareUrl([A, B]), pages);
    const common = await screen.findByRole<HTMLSelectElement>("combobox", { name: "Visualization for all runs" });
    expect(common.disabled).toBe(true);
    expect(within(common).getAllByRole("option").map((o) => o.textContent)).toEqual(["— each its own —"]);
    expect([shownVisualization("run alpha"), shownVisualization("run beta")]).toEqual(["mode_00.mp4", "play.mp4"]);
  });
});

const G = "grid/exp/run-g";

/** Alpha and beta have the visualizations of iterations 9999 (the latest) and 5000, alpha also of 2500;
 * gamma has only files of its own. */
const runWithCheckpoints = ({ params }: Request): RunDetail => {
  const id = params.get("id")!;
  const groups = {
    [A]: [
      checkpointGroup(9999, ["mode_00.mp4", "mode_01.mp4", "mode_02.mp4"], { latest: true }),
      checkpointGroup(5000, ["mode_00.mp4", "mode_01.mp4"]),
      checkpointGroup(2500, ["mode_00.mp4"]),
    ],
    [B]: [checkpointGroup(9999, ["mode_00.mp4", "mode_01.mp4"], { latest: true }), checkpointGroup(5000, ["mode_00.mp4", "mode_03.mp4"])],
    [G]: [checkpointGroup(null, ["mine.mp4"])],
  }[id]!;
  return { ...runDetail(id, { [A]: "run alpha", [B]: "run beta", [G]: "run gamma" }[id]!), visualization_groups: groups };
};

const optionTexts = (select: HTMLElement) => within(select).getAllByRole("option").map((o) => o.textContent);
const figureOf = (index: number) => [...document.querySelectorAll<HTMLElement>(".compare-visualizations > figure")][index];
/** The label of the checkpoint group each run's visualization column shows: "" where it shows none (the
 * line is there, empty, so that the columns' boxes line up); null where the line is missing. */
const shownGroups = () =>
  [...document.querySelectorAll(".compare-visualizations > figure")].map(
    (f) => f.querySelector(".compare-visualization-group")?.textContent?.trim() ?? null,
  );

describe("ComparePage visualization iterations", () => {
  test('"Iteration for all runs" lists "Latest of each" and the iterations at least two runs have', async () => {
    fakeApi({ ...baseRoutes(), "/run": runWithCheckpoints });
    renderAt(compareUrl([A, B, G]), pages);
    const iteration = await screen.findByRole<HTMLSelectElement>("combobox", { name: "Iteration for all runs" });
    expect(optionTexts(iteration)).toEqual(["Latest of each", "9999", "5000"]);
    expect(iteration.value).toBe("");
    // Latest of each: a run with only its own files shows those.
    expect([shownVisualization("run alpha"), shownVisualization("run beta"), shownVisualization("run gamma")]).toEqual([
      "mode_00.mp4",
      "mode_00.mp4",
      "mine.mp4",
    ]);
    expect(optionTexts(visualizationSelect("Visualization for all runs"))).toEqual(["— each its own —", "mode_00.mp4", "mode_01.mp4"]);
    expect(shownGroups()).toEqual(["Iteration 9999 (latest)", "Iteration 9999 (latest)", "Other visualizations"]);
  });

  test("choosing an iteration shows each run's visualizations of it, and says so for a run without it", async () => {
    fakeApi({ ...baseRoutes(), "/run": runWithCheckpoints });
    renderAt(compareUrl([A, B, G]), pages);
    await userEvent.selectOptions(await screen.findByRole("combobox", { name: "Iteration for all runs" }), "5000");
    expect(location()).toBe(`${compareUrl([A, B, G])}&iter=5000`);
    expect(optionTexts(visualizationSelect("Visualization of run alpha"))).toEqual(["mode_00.mp4", "mode_01.mp4"]);
    expect(optionTexts(visualizationSelect("Visualization of run beta"))).toEqual(["mode_00.mp4", "mode_03.mp4"]);
    expect(figureOf(0).querySelector("video")!.getAttribute("src")).toBe(
      `/api/visualization?id=${encodeURIComponent(A)}&name=mode_00.mp4&iteration=5000`,
    );
    expect(within(figureOf(2)).getByText("no visualizations of iteration 5000")).toBeTruthy();
    expect(shownGroups()).toEqual(["Iteration 5000", "Iteration 5000", ""]);
    // "Visualization for all runs" works within the shown groups.
    expect(optionTexts(visualizationSelect("Visualization for all runs"))).toEqual(["— each its own —", "mode_00.mp4"]);
  });

  test("an iteration in the URL is shown; another iteration keeps a run's video when it has that name", async () => {
    fakeApi({ ...baseRoutes(), "/run": runWithCheckpoints });
    renderAt(`${compareUrl([A, B, G])}&iter=9999`, pages);
    const iteration = await screen.findByRole<HTMLSelectElement>("combobox", { name: "Iteration for all runs" });
    expect(iteration.value).toBe("9999");
    await userEvent.selectOptions(visualizationSelect("Visualization of run alpha"), "mode_01.mp4");
    await userEvent.selectOptions(visualizationSelect("Visualization of run beta"), "mode_01.mp4");

    await userEvent.selectOptions(iteration, "5000");
    expect([shownVisualization("run alpha"), shownVisualization("run beta")]).toEqual(["mode_01.mp4", "mode_00.mp4"]);

    await userEvent.selectOptions(iteration, "Latest of each");
    expect(location()).toBe(compareUrl([A, B, G]));
    expect([shownVisualization("run alpha"), shownVisualization("run beta"), shownVisualization("run gamma")]).toEqual([
      "mode_01.mp4",
      "mode_01.mp4",
      "mine.mp4",
    ]);
  });

  test("the visualization for all runs follows the iteration in the runs that have it there", async () => {
    fakeApi({ ...baseRoutes(), "/run": runWithCheckpoints });
    renderAt(`${compareUrl([A, B])}&visualization=mode_01.mp4`, pages);
    const iteration = await screen.findByRole<HTMLSelectElement>("combobox", { name: "Iteration for all runs" });
    expect([shownVisualization("run alpha"), shownVisualization("run beta")]).toEqual(["mode_01.mp4", "mode_01.mp4"]);

    await userEvent.selectOptions(iteration, "5000");
    expect([shownVisualization("run alpha"), shownVisualization("run beta")]).toEqual(["mode_01.mp4", "mode_00.mp4"]);
    expect(location()).toBe(`${compareUrl([A, B])}&visualization=mode_01.mp4&iter=5000`);
  });

  test("an iteration in the URL that fewer than two runs have stays listed and is shown", async () => {
    fakeApi({ ...baseRoutes(), "/run": runWithCheckpoints });
    renderAt(`${compareUrl([A, B, G])}&iter=2500`, pages);
    const iteration = await screen.findByRole<HTMLSelectElement>("combobox", { name: "Iteration for all runs" });
    expect(optionTexts(iteration)).toEqual(["Latest of each", "9999", "5000", "2500"]);
    expect(iteration.value).toBe("2500");
    expect(shownVisualization("run alpha")).toBe("mode_00.mp4");
    expect(within(figureOf(1)).getByText("no visualizations of iteration 2500")).toBeTruthy();
    expect(shownGroups()).toEqual(["Iteration 2500", "", ""]);
  });

  test("runs without an iteration in common: the choice is off", async () => {
    fakeApi({ ...baseRoutes(), "/run": runWithCheckpoints });
    renderAt(compareUrl([A, G]), pages);
    const iteration = await screen.findByRole<HTMLSelectElement>("combobox", { name: "Iteration for all runs" });
    expect(iteration.disabled).toBe(true);
    expect(optionTexts(iteration)).toEqual(["Latest of each"]);
  });
});

describe("ComparePage images", () => {
  /** Every run has the image map_pca.png and one video. */
  const runWithImage = (request: Request) => withVisualizations(run(request), ["map_pca.png", "neighbours_00.mp4"]);

  test("an image chosen for all runs shows as an image in every run; the playback controls count the videos only", async () => {
    fakeApi({ ...baseRoutes(), "/run": runWithImage });
    renderAt(`${compareUrl([A, B])}&visualization=neighbours_00.mp4`, pages);
    const common = await screen.findByRole<HTMLSelectElement>("combobox", { name: "Visualization for all runs" });
    expect(optionTexts(common)).toEqual(["— each its own —", "map_pca.png", "neighbours_00.mp4"]);
    expect(document.querySelectorAll("video").length).toBe(2);
    expect(screen.getByRole("button", { name: /Play all/ })).toBeTruthy();

    await userEvent.selectOptions(common, "map_pca.png");
    expect(location()).toBe(`${compareUrl([A, B])}&visualization=map_pca.png`);
    const images = [...document.querySelectorAll<HTMLImageElement>(".compare-visualizations img")];
    expect(images.map((image) => image.getAttribute("src"))).toEqual(
      [A, B].map((id) => `/api/visualization?id=${encodeURIComponent(id)}&name=map_pca.png&iteration=9999`),
    );
    expect(images[0].closest("a")!.target).toBe("_blank"); // a click opens it at full size
    expect(document.querySelector("video")).toBeNull();
    expect(screen.queryByRole("button", { name: /Play all/ })).toBeNull();
  });

  test("one run shows an image, the other a video", async () => {
    fakeApi({ ...baseRoutes(), "/run": runWithImage });
    renderAt(compareUrl([A, B]), pages);
    await screen.findByRole("combobox", { name: "Visualization for all runs" });
    expect([shownVisualization("run alpha"), shownVisualization("run beta")]).toEqual(["map_pca.png", "map_pca.png"]);
    await userEvent.selectOptions(visualizationSelect("Visualization of run beta"), "neighbours_00.mp4");
    expect(figureOf(0).querySelector("img")).toBeTruthy();
    expect(figureOf(0).querySelector("video")).toBeNull();
    expect(figureOf(1).querySelector("video")!.getAttribute("src")).toBe(
      `/api/visualization?id=${encodeURIComponent(B)}&name=neighbours_00.mp4&iteration=9999`,
    );
  });
});

/** A "Back" button, as the browser's. */
describe("ComparePage visualizations: the install's words and desktop", () => {
  /** An install like `bareServerInfo` whose one source holds the runs of this file, with runs in epochs. */
  const epochs = () => {
    const info = bareServerInfo("epoch");
    return { ...info, sources: [{ ...info.sources[0], name: "grid" }] };
  };

  test("the step word comes from the runs' source", async () => {
    fakeApi({ ...baseRoutes(), "/run": runWithCheckpoints, "/server/info": epochs });
    renderAt(compareUrl([A, B, G]), pages);
    const choice = await screen.findByRole("combobox", { name: "Epoch for all runs" });
    expect(shownGroups()).toEqual(["Epoch 9999 (latest)", "Epoch 9999 (latest)", "Other visualizations"]);
    await userEvent.selectOptions(choice, "5000");
    expect(within(figureOf(2)).getByText("no visualizations of epoch 5000")).toBeTruthy();
  });

  test("right-click on a video: Show in folder with a desktop, the browser's own menu without", async () => {
    fakeApi({ ...baseRoutes(), "/run": runWithCheckpoints, "/server/info": () => serverInfo() });
    const { client, unmount } = renderAt(compareUrl([A, B]), pages);
    await screen.findByRole("combobox", { name: "Iteration for all runs" });
    await waitFor(() => expect(client.getQueryData(queryKeys.serverInfo)).toBeDefined());
    await userEvent.pointer({ keys: "[MouseRight]", target: figureOf(0).querySelector("video")! });
    expect(within(document.querySelector<HTMLElement>(".context-menu")!).getByRole("button", { name: "Show in folder" })).toBeTruthy();
    unmount();

    fakeApi({ ...baseRoutes(), "/run": runWithCheckpoints, "/server/info": epochs });
    const second = renderAt(compareUrl([A, B]), pages);
    await screen.findByRole("combobox", { name: "Epoch for all runs" });
    await waitFor(() => expect(second.client.getQueryData(queryKeys.serverInfo)).toBeDefined());
    await userEvent.pointer({ keys: "[MouseRight]", target: figureOf(0).querySelector("video")! });
    expect(document.querySelector(".context-menu")).toBeNull();
  });
});

function BackButton() {
  const navigate = useNavigate();
  return <button onClick={() => navigate(-1)}>Back</button>;
}

describe("ComparePage history", () => {
  const withBack = {
    "/compare": (
      <>
        <ComparePage />
        <BackButton />
      </>
    ),
  };

  test("a visualization choice replaces the history entry, so Back does not step through the choices", async () => {
    fakeApi({ ...baseRoutes(), "/run": runWithVisualizations });
    renderAt(compareUrl([A, B]), withBack);
    await userEvent.selectOptions(await screen.findByRole("combobox", { name: "Visualization for all runs" }), "mode_01.mp4");
    await userEvent.selectOptions(visualizationSelect("Visualization for all runs"), "mode_00.mp4");
    expect(location()).toBe(`${compareUrl([A, B])}&visualization=mode_00.mp4`);

    await userEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(location()).toBe(`${compareUrl([A, B])}&visualization=mode_00.mp4`);
  });

  test("an iteration choice replaces the history entry", async () => {
    fakeApi({ ...baseRoutes(), "/run": runWithCheckpoints });
    renderAt(compareUrl([A, B]), withBack);
    await userEvent.selectOptions(await screen.findByRole("combobox", { name: "Iteration for all runs" }), "5000");
    await userEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(location()).toBe(`${compareUrl([A, B])}&iter=5000`);
  });

  test("removing a run adds a history entry", async () => {
    const C = "grid/exp/run-c";
    fakeApi({ ...baseRoutes(), "/run": ({ params }: Request) => runDetail(params.get("id")!, params.get("id")!.split("/")[2]) });
    renderAt(compareUrl([A, B, C]), withBack);
    await userEvent.click(await screen.findByRole("button", { name: "Remove run-c from the comparison" }));
    expect(location()).toBe(compareUrl([A, B]));

    await userEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(location()).toBe(compareUrl([A, B, C]));
  });
});

describe("ComparePage curves", () => {
  beforeEach(() => storedCurveView.set(DEFAULT_CURVE_VIEW));
  const slider = () => screen.getByRole<HTMLInputElement>("slider", { name: /Smoothing/ });
  const logY = () => screen.getByRole<HTMLInputElement>("checkbox", { name: "Log y" });
  const xAxis = () => screen.getByRole<HTMLSelectElement>("combobox", { name: "X axis" });

  test("the curve view is the run page's: smoothing, x axis and log y are kept for the browser tab", async () => {
    fakeApi({ ...baseRoutes(), "/run": (request: Request) => ({ ...run(request), scalar_tags: ["Loss/value"] }) });
    const runPage = renderAt(`/run?id=${encodeURIComponent(A)}&tab=curves`, { "/run": <RunPage /> });
    await screen.findByRole("heading", { name: /run alpha/ });
    fireEvent.change(slider(), { target: { value: "0.85" } });
    await userEvent.click(logY());
    await userEvent.selectOptions(xAxis(), "time");
    await userEvent.type(screen.getByRole("searchbox", { name: "Filter curves" }), "loss");
    runPage.unmount();

    const comparePage = renderAt(compareUrl([A, B]), pages);
    await screen.findByRole("link", { name: "run alpha" });
    expect(slider().value).toBe("0.85");
    expect(logY().checked).toBe(true);
    expect(xAxis().value).toBe("time");

    fireEvent.change(slider(), { target: { value: "0.3" } });
    comparePage.unmount();
    expect(storedCurveView.get()).toEqual({ smoothing: 0.3, xAxis: "time", logY: true, open: null, filter: "loss" });
  });
});

describe("ComparePage summary", () => {
  const REWARD = "Train/mean_reward";
  const LOSS = "Loss/value";

  test("the summary sits between the config differences and the curves; adding a curve adds a column", async () => {
    fakeApi({
      ...baseRoutes(),
      "/settings": () => ({ ...settings, pinned_curves: [REWARD] }),
      "/run": (request: Request) => ({ ...run(request), scalar_tags: [REWARD, LOSS] }),
      "/runs": ({ params }: Request) => ({
        runs: [A, B].map((id) => ({
          ...runRow(id, id),
          columns: Object.fromEntries(params.getAll("columns").map((c) => [c, id === A ? 1.5 : 2.5])),
        })),
      }),
    });
    renderAt(compareUrl([A, B]), pages);
    await screen.findByRole("cell", { name: "1.5" });
    const headings = [...document.querySelectorAll(".compare-page h4, .compare-page h5")].map((h) => h.textContent);
    const at = (text: string) => headings.findIndex((h) => h?.startsWith(text));
    expect(at("Config differences")).toBeLessThan(at("Summary"));
    expect(at("Summary")).toBeLessThan(at("Curves"));

    const summaryHeads = () =>
      [...document.querySelectorAll(".compare-summary th")].map((th) => th.textContent);
    expect(summaryHeads()).toEqual(["Run", REWARD]);
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Add curve" }), LOSS);
    await waitFor(() => expect(summaryHeads()).toEqual(["Run", REWARD, LOSS]));
    expect(screen.getAllByRole("cell", { name: "2.5" })).toHaveLength(2);
  });
});

describe("ComparePage remove a chart", () => {
  const REWARD = "Train/mean_reward";
  const LOSS = "Loss/value";
  const routes = () =>
    fakeApi({
      ...baseRoutes(),
      "/settings": () => ({ ...settings, pinned_curves: [REWARD] }),
      "/run": (request: Request) => ({ ...run(request), scalar_tags: [REWARD, LOSS] }),
      "/scalars": ({ params }: Request) =>
        Object.fromEntries(
          params.getAll("ids").map((id) => [
            id,
            Object.fromEntries(params.getAll("tags").map((t) => [t, { steps: [0, 1], wall_times: [10, 20], values: [1, 2] }])),
          ]),
        ),
    });
  // the panels with a chart, not those still loading
  const chartTitles = () =>
    [...document.querySelectorAll(".curve-panel:has(.curve-chart) h5")].map((h) => h.textContent);

  test("the × of a pinned chart takes it out of this view only; Add curve brings it back", async () => {
    const api = routes();
    renderAt(compareUrl([A, B]), pages);
    await waitFor(() => expect(chartTitles()).toEqual([REWARD]));

    await userEvent.click(screen.getByRole("button", { name: `Remove the chart ${REWARD}` }));
    expect(location()).toBe(`${compareUrl([A, B])}&removed=${encodeURIComponent(REWARD)}`);
    expect(chartTitles()).toEqual([]);
    expect(screen.getByText(/No curves shown/)).toBeTruthy();
    expect(api.requests.some((r) => r.method !== "GET")).toBe(false); // the pin is not changed

    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Add curve" }), REWARD);
    await waitFor(() => expect(chartTitles()).toEqual([REWARD]));
    expect(location()).not.toContain("removed=");
  });

  test("the × of an added chart removes it from the URL", async () => {
    routes();
    renderAt(`${compareUrl([A, B])}&tags=${encodeURIComponent(LOSS)}`, pages);
    await waitFor(() => expect(chartTitles()).toEqual([REWARD, LOSS]));
    await userEvent.click(screen.getByRole("button", { name: `Remove the chart ${LOSS}` }));
    expect(location()).toBe(compareUrl([A, B]));
    expect(chartTitles()).toEqual([REWARD]);
  });
});

describe("ComparePage hide and solo", () => {
  const REWARD = "Train/mean_reward";
  const C = "grid/exp/run-c";
  const name = (id: string) => ({ [A]: "run alpha", [B]: "run beta", [C]: "run gamma" })[id] ?? id;
  const routes = () =>
    fakeApi({
      ...baseRoutes(),
      "/settings": () => ({ ...settings, pinned_curves: [REWARD] }),
      "/run": ({ params }: Request) => {
        const id = params.get("id")!;
        return { ...withVisualizations(runDetail(id, name(id)), ["mode_00.mp4"]), scalar_tags: [REWARD] };
      },
      "/runs": () => ({ runs: [A, B, C].map((id) => runRow(id, name(id))) }),
      "/compare/diff": () => ({ folds: [], sections: [], rows: [{ key: "agent.lr", values: { [A]: 1, [B]: 2, [C]: 3 } }] }),
      "/scalars": ({ params }: Request) =>
        Object.fromEntries(
          params.getAll("ids").map((id) => [id, { [REWARD]: { steps: [0, 1], wall_times: [10, 20], values: [1, 2] } }]),
        ),
    });
  /** The chart's runs (its smoothed lines) and whether each is drawn. */
  const drawn = () => {
    expect(charts.size).toBe(1);
    const [chart] = charts;
    return Object.fromEntries(
      chart.opts.series
        .filter((s) => typeof s.label === "string" && !s.label.endsWith("(raw)"))
        .map((s) => [s.label, s.show !== false]),
    );
  };
  /** A run's button in `selector`: its legend dot or its summary row. */
  const toggle = (selector: string, runName: string) =>
    within(document.querySelector<HTMLElement>(selector)!).getByRole("button", { name: `Hide ${runName} in the charts` });
  const dot = (runName: string) => toggle(".compare-legend", runName);
  const scalarRequests = (api: ReturnType<typeof fakeApi>) => api.requests.filter((r) => r.path === "/scalars").length;

  beforeEach(() => storedCurveView.set(DEFAULT_CURVE_VIEW));

  test("clicking a run's dot hides it in the charts without a refetch and dims its entry; the URL keeps it without a history entry", async () => {
    const api = routes();
    renderAt(compareUrl([A, B]), {
      "/compare": (
        <>
          <ComparePage />
          <BackButton />
        </>
      ),
    });
    await screen.findByRole("link", { name: "run alpha" });
    await waitFor(() => expect(drawn()).toEqual({ "run alpha": true, "run beta": true }));
    expect(dot("run alpha").title).toBe("Hide in the charts (Alt-click: show only this run)");
    expect(dot("run alpha").getAttribute("aria-pressed")).toBe("false");
    const fetched = scalarRequests(api);

    await userEvent.click(dot("run alpha"));
    expect(location()).toBe(`${compareUrl([A, B])}&hide=${encodeURIComponent(A)}`);
    expect(drawn()).toEqual({ "run alpha": false, "run beta": true });
    expect(dot("run alpha").getAttribute("aria-pressed")).toBe("true");
    expect(dot("run alpha").title).toBe("Show in the charts (Alt-click: show only this run)");
    expect(dot("run beta").title).toBe("Hide in the charts (Alt-click: show only this run)");
    expect(dot("run alpha").closest(".legend-entry")!.classList.contains("hidden-in-charts")).toBe(true);
    expect(dot("run beta").closest(".legend-entry")!.classList.contains("hidden-in-charts")).toBe(false);
    // the hidden run keeps its color and its place
    const [chart] = charts;
    expect(chart.opts.series.map((s) => s.label)).toEqual([undefined, "run alpha (raw)", "run alpha", "run beta (raw)", "run beta"]);
    expect(chart.opts.series[2].stroke).toBe("#2f7fd8");
    expect(scalarRequests(api)).toBe(fetched);

    await userEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(location()).toBe(`${compareUrl([A, B])}&hide=${encodeURIComponent(A)}`);

    await userEvent.click(dot("run alpha"));
    expect(location()).toBe(compareUrl([A, B]));
    expect(drawn()).toEqual({ "run alpha": true, "run beta": true });
  });

  test("Alt-click shows only that run; Alt-click on it again shows all", async () => {
    routes();
    renderAt(compareUrl([A, B, C]), pages);
    await screen.findByRole("link", { name: "run alpha" });
    await waitFor(() => expect(Object.keys(drawn())).toHaveLength(3));

    fireEvent.click(dot("run beta"), { altKey: true });
    expect(location()).toBe(`${compareUrl([A, B, C])}&hide=${encodeURIComponent(A)}&hide=${encodeURIComponent(C)}`);
    expect(drawn()).toEqual({ "run alpha": false, "run beta": true, "run gamma": false });

    fireEvent.click(dot("run alpha"), { altKey: true }); // another run is the only one shown: now this one is
    expect(drawn()).toEqual({ "run alpha": true, "run beta": false, "run gamma": false });

    fireEvent.click(dot("run alpha"), { altKey: true });
    expect(location()).toBe(compareUrl([A, B, C]));
    expect(drawn()).toEqual({ "run alpha": true, "run beta": true, "run gamma": true });
  });

  test("a click on a summary row hides the run in the charts; a second click shows it", async () => {
    routes();
    renderAt(compareUrl([A, B]), pages);
    await screen.findByRole("link", { name: "run alpha" });
    await waitFor(() => expect(drawn()).toEqual({ "run alpha": true, "run beta": true }));
    const row = () => toggle(".compare-summary", "run alpha");

    await userEvent.click(row());
    expect(location()).toBe(`${compareUrl([A, B])}&hide=${encodeURIComponent(A)}`);
    expect(drawn()).toEqual({ "run alpha": false, "run beta": true });
    expect(row().closest("tr")!.classList.contains("compare-summary-hidden")).toBe(true);
    expect(dot("run alpha").getAttribute("aria-pressed")).toBe("true");

    await userEvent.click(row());
    expect(location()).toBe(compareUrl([A, B]));
    expect(drawn()).toEqual({ "run alpha": true, "run beta": true });
  });

  test("Hide all and Show all in the summary hide and show every run in the charts", async () => {
    routes();
    renderAt(`${compareUrl([A, B, C])}&hide=${encodeURIComponent(B)}`, pages);
    await screen.findByRole("link", { name: "run alpha" });
    await waitFor(() => expect(drawn()).toEqual({ "run alpha": true, "run beta": false, "run gamma": true }));

    await userEvent.click(screen.getByRole("button", { name: "Hide all" }));
    expect(location()).toBe(`${compareUrl([A, B, C])}${[A, B, C].map((id) => `&hide=${encodeURIComponent(id)}`).join("")}`);
    expect(drawn()).toEqual({ "run alpha": false, "run beta": false, "run gamma": false });

    await userEvent.click(screen.getByRole("button", { name: "Show all" }));
    expect(location()).toBe(compareUrl([A, B, C]));
    expect(drawn()).toEqual({ "run alpha": true, "run beta": true, "run gamma": true });
  });

  test("a hidden run's summary row is dimmed; the visualizations and the config differences still list it", async () => {
    routes();
    renderAt(`${compareUrl([A, B])}&hide=${encodeURIComponent(B)}`, pages);
    await screen.findByRole("link", { name: "run alpha" });
    await waitFor(() => expect(document.querySelectorAll(".compare-summary tbody tr")).toHaveLength(2));
    const dimmed = [...document.querySelectorAll(".compare-summary tr.compare-summary-hidden")].map((tr) => tr.textContent);
    expect(dimmed).toEqual([expect.stringContaining("run beta")]);
    await waitFor(() =>
      expect(screen.getAllByRole("columnheader").map((th) => th.textContent)).toContain("run beta"),
    );
    const captions = [...document.querySelectorAll(".compare-visualizations > figure > figcaption")].map((c) => c.textContent);
    expect(captions).toEqual(["run alpha", "run beta"]);
    expect(shownGroups()).toEqual(["Iteration 9999 (latest)", "Iteration 9999 (latest)"]);
  });
});
