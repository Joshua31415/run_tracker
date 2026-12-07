// @vitest-environment happy-dom
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, test, vi } from "vitest";
import { queryKeys } from "../api/hooks";
import type { CheckpointGroup } from "../api/types";
import { fakeApi, HttpError } from "../test/fakeApi";
import { bareServerInfo, checkpointGroup, serverInfo } from "../test/fixtures";
import { renderAt } from "../test/render";
import { VisualizationPanel } from "./VisualizationPanel";

const RUN = "grid/exp/run-1";

/** The panel with the run's groups; the chosen group is kept here, as the run page keeps it in the URL. */
function Harness({ groups, keysOnAll, step = "iteration" }: { groups: CheckpointGroup[]; keysOnAll?: boolean; step?: string }) {
  const [selected, setSelected] = useState(groups.find((g) => g.latest) ?? groups[0]);
  return (
    <VisualizationPanel
      runId={RUN}
      step={step}
      groups={groups}
      selected={selected}
      onSelect={setSelected}
      runDir="/videos/run-1"
      keysOnAll={keysOnAll}
    />
  );
}

const showGroups = (groups: CheckpointGroup[]) => renderAt("/", { "/": <Harness groups={groups} /> });
const show = (names: string[]) => showGroups([checkpointGroup(9999, names, { latest: true })]);

/** The bodies of the requests to open a folder. */
const opened = (api: ReturnType<typeof fakeApi>) => api.requests.filter((r) => r.path === "/open-folder").map((r) => r.body);
const captions = () => [...document.querySelectorAll(".video-player-name")].map((c) => c.textContent);
const sources = () => [...document.querySelectorAll("video")].map((v) => v.getAttribute("src"));
const checkpointSelect = () => screen.getByRole<HTMLSelectElement>("combobox", { name: "Checkpoint" });

describe("VisualizationPanel", () => {
  const times = () => [...document.querySelectorAll("video")].map((v) => v.currentTime);
  const twoVideos = (keysOnAll: boolean) =>
    renderAt("/", { "/": <Harness groups={[checkpointGroup(9999, ["a.mp4", "b.mp4"], { latest: true })]} keysOnAll={keysOnAll} /> });

  test("with keysOnAll, → and ← step all videos before any video or button was clicked", async () => {
    twoVideos(true);
    await userEvent.keyboard("{ArrowRight}");
    expect(times()).toEqual([0.03, 0.03]); // the middle of the second frame, 1/50 s frames
    await userEvent.keyboard("{ArrowLeft}");
    expect(times()).toEqual([0.01, 0.01]);
  });

  test("without keysOnAll, the keys do nothing until a video or a button was clicked", async () => {
    twoVideos(false);
    await userEvent.keyboard("{ArrowRight}");
    expect(times()).toEqual([0, 0]);
  });

  test("Open folder asks the server to open the shown checkpoint's folder, and says so", async () => {
    const api = fakeApi({ "/server/info": () => serverInfo(), "POST /open-folder": () => ({ path: "/videos/run-1/iter_009999" }) });
    show(["mode_00.mp4"]);
    await userEvent.click(await screen.findByRole("button", { name: "Open folder" }));
    expect(await screen.findByText("Opened on the desktop")).toBeTruthy();
    expect(opened(api)).toEqual([{ run_id: RUN, what: "visualizations", iteration: 9999 }]);
  });

  test("Open folder of the own files sends no iteration; a server refusal shows its reason", async () => {
    const api = fakeApi({
      "/server/info": () => serverInfo(),
      "POST /open-folder": () => {
        throw new HttpError(404, "The folder does not exist (yet): /videos/run-1");
      },
    });
    showGroups([checkpointGroup(null, ["mine.mp4"])]);
    await userEvent.click(await screen.findByRole("button", { name: "Open folder" }));
    expect(await screen.findByText(/The folder does not exist \(yet\)/)).toBeTruthy();
    expect(opened(api)).toEqual([{ run_id: RUN, what: "visualizations", iteration: null }]);
  });

  test("right-click on a video → Show in folder asks for that file in the shown checkpoint's folder", async () => {
    const api = fakeApi({
      "/server/info": () => serverInfo(),
      "POST /open-folder": () => ({ path: "/videos/run-1/iter_009999/mode_01.mp4" }),
    });
    show(["mode_00.mp4", "mode_01.mp4"]);
    await screen.findByRole("button", { name: "Open folder" }); // the capabilities have loaded
    const second = document.querySelectorAll<HTMLElement>("video")[1];
    await userEvent.pointer({ keys: "[MouseRight]", target: second });
    const menu = within(document.querySelector<HTMLElement>(".context-menu")!);
    expect(menu.getByText("mode_01.mp4")).toBeTruthy();
    await userEvent.click(menu.getByRole("button", { name: "Show in folder" }));
    expect(await screen.findByText("Opened on the desktop")).toBeTruthy();
    expect(opened(api)).toEqual([{ run_id: RUN, what: "visualizations", iteration: 9999, file: "mode_01.mp4" }]);
  });

  test("Show in folder: a server refusal shows its reason", async () => {
    fakeApi({
      "/server/info": () => serverInfo(),
      "POST /open-folder": () => {
        throw new HttpError(404, "No visualization mine.mp4 in /videos/run-1");
      },
    });
    showGroups([checkpointGroup(null, ["mine.mp4"])]);
    await screen.findByRole("button", { name: "Open folder" }); // the capabilities have loaded
    await userEvent.pointer({ keys: "[MouseRight]", target: document.querySelector<HTMLElement>("video")! });
    await userEvent.click(screen.getByRole("button", { name: "Show in folder" }));
    expect(await screen.findByText(/No visualization mine.mp4/)).toBeTruthy();
  });

  test("without a desktop: no Open folder, and a right-click leaves the browser's own menu", async () => {
    const api = fakeApi({ "/server/info": () => bareServerInfo() });
    const { client } = show(["mode_00.mp4"]);
    await waitFor(() => expect(client.getQueryData(queryKeys.serverInfo)).toBeDefined());
    expect(screen.queryByRole("button", { name: "Open folder" })).toBeNull();
    expect(screen.getByRole("button", { name: "Copy path" })).toBeTruthy();
    await userEvent.pointer({ keys: "[MouseRight]", target: document.querySelector<HTMLElement>("video")! });
    expect(document.querySelector(".context-menu")).toBeNull();
    expect(opened(api)).toEqual([]);
  });

  test("while the capabilities load, there is no Open folder", () => {
    fakeApi({ "/server/info": () => new Promise(() => {}) });
    show(["mode_00.mp4"]);
    expect(screen.queryByRole("button", { name: "Open folder" })).toBeNull();
  });

  test("the checkpoint selector uses the run's step word", () => {
    renderAt("/", {
      "/": <Harness step="epoch" groups={[checkpointGroup(20, ["a.mp4"], { latest: true }), checkpointGroup(10, ["b.mp4"])]} />,
    });
    expect(within(checkpointSelect()).getAllByRole("option").map((o) => o.textContent)).toEqual(["Epoch 20 (latest)", "Epoch 10"]);
  });

  test("with one video: the speed only; with two or more: Play all, Pause all and To start", () => {
    const one = show(["play.mp4"]);
    expect(screen.getByRole("slider", { name: "Playback speed" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Play all/ })).toBeNull();
    one.unmount();

    show(["mode_00.mp4", "mode_01.mp4"]);
    for (const name of [/Play all/, "Pause all", /To start/]) expect(screen.getByRole("button", { name })).toBeTruthy();
  });

  test("Play all plays every video and says how many could not be played", async () => {
    vi.spyOn(HTMLMediaElement.prototype, "readyState", "get").mockReturnValue(4);
    const play = vi.spyOn(HTMLMediaElement.prototype, "play").mockRejectedValue(new Error("NotSupportedError"));
    show(["mode_00.mp4", "mode_01.mp4"]);
    await userEvent.click(screen.getByRole("button", { name: /Play all/ }));
    expect(await screen.findByText("2 of 2 videos could not be played.")).toBeTruthy();
    expect(play).toHaveBeenCalledTimes(2);
  });

  test("a run with several groups: a checkpoint selector, the latest first; another choice shows that group's visualizations, folder and note", async () => {
    const note = "Rendered without the termination terms base_contact.";
    showGroups([
      checkpointGroup(9999, ["mode_00.mp4", "mode_01.mp4"], { latest: true }),
      checkpointGroup(7500, ["mode_00.mp4", "mode_02.mp4", "mode_03.mp4"], { note }),
      checkpointGroup(null, ["mine.mp4"]),
    ]);
    const select = checkpointSelect();
    expect(within(select).getAllByRole("option").map((o) => o.textContent)).toEqual([
      "Iteration 9999 (latest)",
      "Iteration 7500",
      "Other visualizations",
    ]);
    expect(select.selectedOptions[0].textContent).toBe("Iteration 9999 (latest)");
    expect(screen.getByRole("heading", { name: "Visualizations (2)" })).toBeTruthy();
    expect(screen.getByText("/videos/iter_009999")).toBeTruthy();
    expect(screen.queryByText(note, { exact: false })).toBeNull();

    await userEvent.selectOptions(select, "Iteration 7500");
    expect(captions()).toEqual(["mode_00.mp4", "mode_02.mp4", "mode_03.mp4"]);
    expect(sources()).toEqual(
      ["mode_00.mp4", "mode_02.mp4", "mode_03.mp4"].map((n) => `/api/visualization?id=${encodeURIComponent(RUN)}&name=${n}&iteration=7500`),
    );
    expect(screen.getByRole("heading", { name: "Visualizations (3)" })).toBeTruthy();
    expect(screen.getByText("/videos/iter_007500")).toBeTruthy();
    expect(screen.getByText(note, { exact: false })).toBeTruthy();

    await userEvent.selectOptions(select, "Other visualizations");
    expect(captions()).toEqual(["mine.mp4"]);
    expect(sources()).toEqual([`/api/visualization?id=${encodeURIComponent(RUN)}&name=mine.mp4`]); // own files: no iteration
    expect(screen.getByText("/videos")).toBeTruthy();
    expect(screen.queryByText(note, { exact: false })).toBeNull();
  });

  test("an image is shown as an image next to the videos, and a click opens it at full size in a new tab", () => {
    show(["map_pca.png", "neighbours_00.mp4", "neighbours_01.mp4"]);
    expect(screen.getByRole("heading", { name: "Visualizations (3)" })).toBeTruthy();
    const image = screen.getByRole<HTMLImageElement>("img", { name: "map_pca.png" });
    const src = `/api/visualization?id=${encodeURIComponent(RUN)}&name=map_pca.png&iteration=9999`;
    expect(image.getAttribute("src")).toBe(src);
    const link = image.closest("a")!;
    expect([link.getAttribute("href"), link.target]).toEqual([src, "_blank"]);
    expect(image.closest("figure")!.textContent).toBe("map_pca.png"); // its caption, and no player bar
    expect(sources()).toEqual(
      ["neighbours_00.mp4", "neighbours_01.mp4"].map((n) => `/api/visualization?id=${encodeURIComponent(RUN)}&name=${n}&iteration=9999`),
    );
    // the playback controls count the videos only
    expect(screen.getByRole("button", { name: /Play all/ })).toBeTruthy();
  });

  test("images alone: no playback controls", () => {
    show(["map_pca.png", "curve.png"]);
    expect(screen.getAllByRole("img").map((img) => img.getAttribute("alt"))).toEqual(["map_pca.png", "curve.png"]);
    expect(document.querySelector("video")).toBeNull();
    expect(screen.queryByRole("slider", { name: "Playback speed" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Play all/ })).toBeNull();
  });

  test("an image that cannot be loaded says so", async () => {
    show(["map_pca.png"]);
    fireEvent.error(screen.getByRole("img", { name: "map_pca.png" }));
    expect(await screen.findByText("cannot show this file")).toBeTruthy();
  });

  test("right-click on an image → Show in folder asks for that file", async () => {
    const api = fakeApi({
      "/server/info": () => serverInfo(),
      "POST /open-folder": () => ({ path: "/videos/run-1/iter_009999/map_pca.png" }),
    });
    show(["map_pca.png", "neighbours_00.mp4"]);
    await screen.findByRole("button", { name: "Open folder" }); // the capabilities have loaded
    await userEvent.pointer({ keys: "[MouseRight]", target: screen.getByRole("img", { name: "map_pca.png" }) });
    await userEvent.click(screen.getByRole("button", { name: "Show in folder" }));
    expect(await screen.findByText("Opened on the desktop")).toBeTruthy();
    expect(opened(api)).toEqual([{ run_id: RUN, what: "visualizations", iteration: 9999, file: "map_pca.png" }]);
  });

  test("the note on how the visualizations were made is a warning, as on the Run policy button and the play bar", () => {
    const note = "Rendered without the termination terms base_contact.";
    showGroups([checkpointGroup(9999, ["mode_00.mp4"], { latest: true, note })]);
    const shown = screen.getByText(`⚠ ${note}`);
    expect(shown.className).toBe("visualization-note"); // its color is the warning color, not muted
  });

  test("a checkpoint's folder says that the run's own files go in the run's folder", async () => {
    showGroups([checkpointGroup(9999, ["mode_00.mp4"], { latest: true }), checkpointGroup(null, ["mine.mp4"])]);
    expect(screen.getByText("/videos/iter_009999").title).toBe(
      "/videos/iter_009999\n\nRendered visualizations of this checkpoint. Your own files go in /videos/run-1.",
    );
    await userEvent.selectOptions(checkpointSelect(), "Other visualizations");
    expect(screen.getByText("/videos").title).toBe("/videos"); // the run's own folder
  });

  test('"Copy path" copies the shown group\'s folder', async () => {
    showGroups([checkpointGroup(9999, ["mode_00.mp4"], { latest: true }), checkpointGroup(7500, ["mode_00.mp4"])]);
    await userEvent.selectOptions(checkpointSelect(), "Iteration 7500");
    await userEvent.click(screen.getByRole("button", { name: "Copy path" }));
    expect(await screen.findByText("Copied")).toBeTruthy();
    expect(await navigator.clipboard.readText()).toBe("/videos/iter_007500"); // user-event's clipboard
  });

  test("a run with one group shows no selector", () => {
    showGroups([checkpointGroup(9999, ["mode_00.mp4"], { latest: true })]);
    expect(screen.queryByRole("combobox", { name: "Checkpoint" })).toBeNull();
    expect(captions()).toEqual(["mode_00.mp4"]);
  });

  test("a run without visualizations shows the run's folder and says where to put them", () => {
    showGroups([]);
    expect(screen.getByRole("heading", { name: "Visualizations (0)" })).toBeTruthy();
    expect(screen.getByText("/videos/run-1")).toBeTruthy();
    expect(
      screen.getByText("No visualizations yet. Put videos (.mp4, .webm) or images (.png, .jpg, .webp) in this folder."),
    ).toBeTruthy();
    expect(screen.queryByRole("combobox", { name: "Checkpoint" })).toBeNull();
  });
});
