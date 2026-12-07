// @vitest-environment happy-dom
import { render, screen, waitFor } from "@testing-library/react";
import { act } from "react";
import { describe, expect, test } from "vitest";
import { queryKeys } from "../api/hooks";
import { fakeApi, offline } from "../test/fakeApi";
import { bareServerInfo, serverInfo } from "../test/fixtures";
import { testQueryClient, withClient } from "../test/render";
import { RenderProgress } from "./RenderProgress";

describe("RenderProgress", () => {
  test('RenderProgress shows "Render status unavailable" when its query fails', async () => {
    fakeApi({ "/server/info": () => serverInfo(), "/render/status": offline });
    render(<RenderProgress />, { wrapper: withClient(testQueryClient()) });
    const text = await screen.findByText("Render status unavailable");
    expect(text.closest("[title]")?.getAttribute("title")).toBe("Failed to fetch");
  });

  test("the panel names the runs being evaluated", async () => {
    const progress = {
      started_at: 1_795_000_000, total: 2, done: 2, failed: 0, visualizations_total: 16, visualizations_done: 16, current: [],
      finished_at: null, evaluations_total: 5, evaluations_done: 1, evaluations_failed: 0,
      evaluating: ["grid/exp/2026-11-26_09-06-05_push-kp"],
    };
    fakeApi({ "/server/info": () => serverInfo(), "/render/status": () => ({ enabled: true, running: true, progress }) });
    render(<RenderProgress />, { wrapper: withClient(testQueryClient()) });
    const label = await screen.findByText("Evaluating 2 of 5 checkpoints");
    const panel = label.parentElement?.querySelector("[role=tooltip]");
    expect(panel?.textContent).toContain("2 of 2 checkpoints rendered, 16 visualizations. 1 of 5 checkpoints evaluated so far.");
    expect(panel?.textContent).toContain("Evaluating now");
    expect([...(panel?.querySelectorAll("li") ?? [])].map((li) => li.textContent)).toEqual(["2026-11-26_09-06-05_push-kp"]);
  });

  test("the panel says what the last render did when none runs", async () => {
    fakeApi({ "/server/info": () => serverInfo(), "/render/status": () => ({ enabled: true, running: false, progress: null }) });
    render(<RenderProgress />, { wrapper: withClient(testQueryClient()) });
    const label = await screen.findByText("No render running");
    expect(label.parentElement?.querySelector("[role=tooltip]")?.textContent).toBe("Render: not running; none has run yet.");
  });

  test("nothing while the install's capabilities load", async () => {
    const api = fakeApi({
      "/server/info": () => new Promise(() => {}),
      "/render/status": () => ({ enabled: true, running: false, progress: null }),
    });
    const { container } = render(<RenderProgress />, { wrapper: withClient(testQueryClient()) });
    await waitFor(() => expect(api.requests.some((r) => r.path === "/server/info")).toBe(true));
    expect(container.textContent).toBe("");
  });

  test("the render status is not asked for while that is unknown or when the install renders nothing", async () => {
    let answer: (info: unknown) => void = () => {};
    const api = fakeApi({
      "/server/info": () => new Promise((r) => (answer = r)),
      "/render/status": () => ({ enabled: false, running: false, progress: null }),
    });
    const client = testQueryClient();
    render(<RenderProgress />, { wrapper: withClient(client) });
    await waitFor(() => expect(api.requests.some((r) => r.path === "/server/info")).toBe(true));
    answer(bareServerInfo());
    await waitFor(() => expect(client.getQueryData(queryKeys.serverInfo)).toBeDefined());
    await act(() => new Promise((r) => setTimeout(r, 20)));
    expect(api.requests.filter((r) => r.path === "/render/status")).toEqual([]);
  });

  test("nothing when the install renders no visualizations", async () => {
    fakeApi({
      "/server/info": () => bareServerInfo(),
      "/render/status": () => ({ enabled: false, running: false, progress: null }),
    });
    const client = testQueryClient();
    const { container } = render(<RenderProgress />, { wrapper: withClient(client) });
    await waitFor(() => expect(client.getQueryData(queryKeys.serverInfo)).toBeDefined());
    expect(container.textContent).toBe("");
  });
});
