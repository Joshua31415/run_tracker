// @vitest-environment happy-dom
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import { queryKeys } from "../api/hooks";
import type { CheckpointGroup } from "../api/types";
import { fakeApi, HttpError, offline, type Routes } from "../test/fakeApi";
import { bareServerInfo, checkpointGroup, playCheck, playStatus, serverInfo } from "../test/fixtures";
import { testQueryClient, withClient } from "../test/render";
import { RunPolicyButton } from "./RunPolicyButton";

const ID = "grid/exp/run-1";
// The checkpoint the check names: `playCheck` answers with model_100.pt.
const TITLE = "Play model_100.pt in Isaac Lab on the desktop's screen";

function show(routes: Routes, chosen?: CheckpointGroup, step = "iteration") {
  const api = fakeApi({
    "/server/info": () => serverInfo(),
    "/play/status": () => playStatus(),
    "/play/check": () => playCheck(),
    ...routes,
  });
  const client = testQueryClient();
  render(<RunPolicyButton runId={ID} chosen={chosen} step={step} />, { wrapper: withClient(client) });
  return { ...api, client };
}

/** The button once the status and the check have loaded (it is disabled until then). */
async function button(title: string | RegExp, name: string = "Run policy") {
  const b = await screen.findByRole("button", { name });
  await waitFor(() => expect(b.getAttribute("title")).toMatch(title));
  return b as HTMLButtonElement;
}

describe("RunPolicyButton", () => {
  test("is enabled when the check says the run can play", async () => {
    const api = show({});
    expect((await button(TITLE)).disabled).toBe(false);
    expect(screen.getByRole("button", { name: "Run policy" }).getAttribute("title")).toBe(TITLE);
    const check = api.requests.find((r) => r.path === "/play/check")!;
    expect(check.params.get("id")).toBe(ID);
    expect(check.params.has("checkpoint")).toBe(false); // the newest
  });

  test("checks the chosen checkpoint and names its iteration", async () => {
    const api = show({ "/play/check": () => playCheck({ checkpoint: "model_50.pt" }) }, checkpointGroup(50, []));
    const b = await button("Play model_50.pt in Isaac Lab on the desktop's screen", "Run policy (iteration 50)");
    expect(b.disabled).toBe(false);
    expect(api.requests.find((r) => r.path === "/play/check")!.params.get("checkpoint")).toBe("model_50.pt");
  });

  test('with "Other videos" chosen, it checks the newest and keeps its plain label', async () => {
    const api = show({}, checkpointGroup(null, ["mine.mp4"]));
    await button(TITLE);
    expect(api.requests.find((r) => r.path === "/play/check")!.params.has("checkpoint")).toBe(false);
  });

  test("is disabled with the check's reason as its title", async () => {
    const reason = "This run has no checkpoint on this computer.";
    show({ "/play/check": () => playCheck({ available: false, reason }) });
    expect((await button(reason)).disabled).toBe(true);
  });

  test("shows the warning in its title after the first sentence", async () => {
    const warning = "The lab's current code differs from this run's training: terminations only in playback: box_toppled.";
    show({ "/play/check": () => playCheck({ warning }) });
    const b = await button(warning);
    expect(b.disabled).toBe(false);
    expect(b.getAttribute("title")).toBe(`${TITLE}\n\n⚠ ${warning}`);
  });

  test("clicking starts the playback of the chosen checkpoint", async () => {
    const api = show({ "POST /play/start": () => playStatus({ running: true, run_id: ID }) }, checkpointGroup(50, []));
    await userEvent.click(await button(/^Play /, "Run policy (iteration 50)"));
    await waitFor(() => expect(api.requests.some((r) => r.method === "POST")).toBe(true));
    const start = api.requests.find((r) => r.method === "POST")!;
    expect(start.path).toBe("/play/start");
    expect(start.body).toEqual({ run_id: ID, checkpoint: "model_50.pt" });
  });

  test("without a checkpoint given, the server picks the newest", async () => {
    const api = show({ "POST /play/start": () => playStatus({ running: true, run_id: ID }) });
    await userEvent.click(await button(TITLE));
    await waitFor(() => expect(api.requests.some((r) => r.method === "POST")).toBe(true));
    expect(api.requests.find((r) => r.method === "POST")!.body).toEqual({ run_id: ID, checkpoint: null });
  });

  test("a refused start shows the server's text in an error line", async () => {
    const text = "A policy is already playing: grid/exp/run-2. Stop it first.";
    show({
      "POST /play/start": () => {
        throw new HttpError(409, text);
      },
    });
    await userEvent.click(await button(TITLE));
    expect((await screen.findByRole("alert")).textContent).toContain(text);
    await userEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  test("is disabled while a policy plays, of any run", async () => {
    show({ "/play/status": () => playStatus({ running: true, run_id: "grid/exp/run-2", checkpoint: "model_9.pt" }) });
    expect((await button("A policy is already playing")).disabled).toBe(true);
  });

  test("is not shown when Run policy is switched off", async () => {
    const { client } = show({ "/play/status": () => playStatus({ enabled: false, reason: "Run policy is switched off." }) });
    await waitFor(() => expect(client.getQueryData(queryKeys.playStatus)).toBeDefined());
    expect(screen.queryByRole("button", { name: "Run policy" })).toBeNull();
  });

  test("is disabled with the error as its title when the status cannot be loaded", async () => {
    show({ "/play/status": offline });
    const b = await button("Could not load the playback status: Failed to fetch");
    expect(b.disabled).toBe(true);
  });

  test("names what the install plays in and the run's step word", async () => {
    show({ "/server/info": () => bareServerInfo("epoch", "Other Sim") }, checkpointGroup(50, []), "epoch");
    const b = await button(/in Other Sim on the desktop's screen$/, "Run policy (epoch 50)");
    expect(b.title).not.toContain("Isaac Lab");
  });

  test("is not shown while the install's capabilities load", async () => {
    const { client } = show({ "/server/info": () => new Promise(() => {}) });
    await waitFor(() => expect(client.getQueryData(queryKeys.playStatus)).toBeDefined());
    expect(screen.queryByRole("button", { name: "Run policy" })).toBeNull();
  });
});
