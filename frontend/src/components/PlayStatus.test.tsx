// @vitest-environment happy-dom
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { act } from "react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { queryKeys } from "../api/hooks";
import { formatUnixTime } from "../lib/format";
import { fakeApi, HttpError, type Routes } from "../test/fakeApi";
import { bareServerInfo, playCheck, playStatus, runRow, serverInfo } from "../test/fixtures";
import { renderAt } from "../test/render";
import { PlayStatus } from "./PlayStatus";

const ID = "grid/exp/run-1";
const STARTED = 1_763_470_920; // unix seconds
const playing = playStatus({ running: true, run_id: ID, checkpoint: "model_9999.pt", num_envs: 8, started_at: STARTED });
const failed = playStatus({
  run_id: ID,
  checkpoint: "model_9999.pt",
  started_at: STARTED,
  ended_at: STARTED + 5,
  error: "line 1\nline 2",
});

function show(routes: Routes) {
  const api = fakeApi({
    "/server/info": () => serverInfo(),
    "/runs": () => ({ runs: [runRow(ID, "gait-k8"), runRow("local/exp/run-1", "gait-k8")] }),
    "/play/check": () => playCheck(),
    ...routes,
  });
  const { client, unmount } = renderAt("/", { "/": <PlayStatus /> });
  return { ...api, client, unmount };
}

const statusLoaded = (client: ReturnType<typeof show>["client"]) =>
  waitFor(() => expect(client.getQueryData(queryKeys.playStatus)).toBeDefined());

describe("PlayStatus", () => {
  beforeEach(() => localStorage.clear());

  test("shows nothing while nothing plays", async () => {
    const { client } = show({ "/play/status": () => playStatus() });
    await statusLoaded(client);
    expect(screen.queryByRole("status", { name: "Playback" })).toBeNull();
  });

  test("while a policy plays: the run as a link, since when, the checkpoint and the envs, and Stop", async () => {
    show({ "/play/status": () => playing });
    const line = await screen.findByRole("status", { name: "Playback" });
    await within(line).findByRole("link", { name: "gait-k8 (grid)" });
    expect(line.textContent).toContain(
      `▶ Playing gait-k8 (grid) in Isaac Lab on the desktop's screen since ${formatUnixTime(STARTED)} (model_9999.pt, 8 envs)`,
    );
    expect(within(line).getByRole("link").getAttribute("href")).toBe(`/run?id=${encodeURIComponent(ID)}`);
    expect(within(line).getByRole("button", { name: "Stop" })).toBeTruthy();
  });

  test("names what the install plays in", async () => {
    show({ "/server/info": () => bareServerInfo("iteration", "Other Sim"), "/play/status": () => playing });
    const line = await screen.findByRole("status", { name: "Playback" });
    await within(line).findByRole("link", { name: "gait-k8 (grid)" });
    expect(line.textContent).toContain("▶ Playing gait-k8 (grid) in Other Sim on the desktop's screen since");
    expect(line.textContent).not.toContain("Isaac Lab");
  });

  test("while the capabilities load, a playback shows with a generic target, and Stop", async () => {
    show({ "/server/info": () => new Promise(() => {}), "/play/status": () => playing });
    const line = await screen.findByRole("status", { name: "Playback" });
    expect(line.textContent).toContain("in the simulator on the desktop's screen since");
    expect(within(line).getByRole("button", { name: "Stop" })).toBeTruthy();
  });

  test("names the run by its ID when it is not in the runs list", async () => {
    show({ "/runs": () => ({ runs: [] }), "/play/status": () => playing });
    const line = await screen.findByRole("status", { name: "Playback" });
    expect((await within(line).findByRole("link")).textContent).toBe(ID);
  });

  test("shows the warning of the playing checkpoint", async () => {
    const warning = "The lab's current code differs from this run's training: terminations only in playback: x.";
    const api = show({ "/play/status": () => playing, "/play/check": () => playCheck({ warning }) });
    const line = await screen.findByRole("status", { name: "Playback" });
    expect((await within(line).findByText(`⚠ ${warning}`)).textContent).toBeTruthy();
    const check = api.requests.find((r) => r.path === "/play/check")!;
    expect([check.params.get("id"), check.params.get("checkpoint")]).toEqual([ID, "model_9999.pt"]);
  });

  test("Stop ends the playback", async () => {
    const api = show({ "/play/status": () => playing, "POST /play/stop": () => playStatus({ run_id: ID }) });
    const line = await screen.findByRole("status", { name: "Playback" });
    api.routes["/play/status"] = () => playStatus({ run_id: ID });
    await userEvent.click(within(line).getByRole("button", { name: "Stop" }));
    const stop = api.requests.find((r) => r.method === "POST")!;
    expect([stop.path, stop.body]).toEqual(["/play/stop", {}]);
    await waitFor(() => expect(screen.queryByRole("status", { name: "Playback" })).toBeNull());
  });

  test("a failed Stop shows the server's text", async () => {
    show({
      "/play/status": () => playing,
      "POST /play/stop": () => {
        throw new HttpError(500, "systemctl failed");
      },
    });
    const line = await screen.findByRole("status", { name: "Playback" });
    await userEvent.click(within(line).getByRole("button", { name: "Stop" }));
    expect((await screen.findByRole("alert")).textContent).toContain("systemctl failed");
  });

  test("after a failed playback: the error with the log lines, until dismissed", async () => {
    const { client } = show({ "/play/status": () => failed });
    const line = await screen.findByRole("status", { name: "Playback" });
    await within(line).findByText(/gait-k8 \(grid\)/);
    expect(line.textContent).toContain(`The playback of gait-k8 (grid) ended with an error at ${formatUnixTime(STARTED + 5)}.`);
    expect(line.querySelector("pre")!.textContent).toBe("line 1\nline 2");

    await userEvent.click(within(line).getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByRole("status", { name: "Playback" })).toBeNull();

    // A refetch of the same failure keeps it dismissed.
    await act(() => client.invalidateQueries({ queryKey: queryKeys.playStatus }));
    expect(screen.queryByRole("status", { name: "Playback" })).toBeNull();

    // The next playback that fails shows again.
    act(() => client.setQueryData(queryKeys.playStatus, { ...failed, started_at: STARTED + 60, error: "line 3" }));
    expect((await screen.findByRole("status", { name: "Playback" })).querySelector("pre")!.textContent).toBe("line 3");
  });

  test("a dismissed failure stays dismissed after a reload", async () => {
    const first = show({ "/play/status": () => failed });
    await userEvent.click(within(await screen.findByRole("status", { name: "Playback" })).getByRole("button", { name: "Dismiss" }));
    first.unmount();

    const { client } = show({ "/play/status": () => failed });
    await statusLoaded(client);
    expect(screen.queryByRole("status", { name: "Playback" })).toBeNull();
  });

  test("without storage a dismissed failure stays dismissed until a reload", async () => {
    vi.stubGlobal("localStorage", undefined); // undone after each test (see `test/render.tsx`)
    const first = show({ "/play/status": () => failed });
    await userEvent.click(within(await screen.findByRole("status", { name: "Playback" })).getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByRole("status", { name: "Playback" })).toBeNull();
    first.unmount();

    show({ "/play/status": () => failed });
    expect(await screen.findByRole("status", { name: "Playback" })).toBeTruthy();
  });

  test("shows nothing when Run policy is switched off", async () => {
    const off = { ...failed, enabled: false, reason: "Run policy is switched off." };
    const { client } = show({ "/play/status": () => off });
    await statusLoaded(client);
    expect(screen.queryByRole("status", { name: "Playback" })).toBeNull();
  });

  test("shows nothing when the status cannot be loaded", async () => {
    const { client } = show({
      "/play/status": () => {
        throw new HttpError(500, "boom");
      },
    });
    await waitFor(() => expect(client.getQueryState(queryKeys.playStatus)?.status).toBe("error"));
    expect(screen.queryByRole("status", { name: "Playback" })).toBeNull();
  });

  test("hides the line when a refetch of the status fails", async () => {
    const api = show({ "/play/status": () => playing });
    const { client } = api;
    await screen.findByRole("status", { name: "Playback" });
    api.routes["/play/status"] = () => {
      throw new HttpError(500, "boom");
    };
    await act(() => client.invalidateQueries({ queryKey: queryKeys.playStatus }));
    await waitFor(() => expect(screen.queryByRole("status", { name: "Playback" })).toBeNull());
  });
});
