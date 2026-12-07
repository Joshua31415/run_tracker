// @vitest-environment happy-dom
import { act, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test, vi } from "vitest";
import type { QueueAnswer, QueueJob } from "../api/types";
import { fakeApi, offline } from "../test/fakeApi";
import { baseRoutes, runRow } from "../test/fixtures";
import { renderAt } from "../test/render";
import { formatStarted } from "../lib/format";
import { ClusterPage } from "./ClusterPage";

const pending: QueueJob = {
  job_id: "22045218_[0-24]", name: "motion-v1-1-rollouts", state: "PENDING", time_used: "0:00", time_limit: "6:00:00",
  partition: "gpuhe.24h", cpus: 8, memory: "32G", gpus: "1× nvidia_geforce_rtx_4090", reason: "Priority",
  start: "2026-11-23T15:10:38", submitted: "2026-11-23T13:02:52",
};
const running: QueueJob = {
  ...pending, job_id: "22044000", name: "Push-Gait_gait-base-k1", state: "RUNNING", time_used: "3:12:05",
  time_limit: "1-00:00:00", reason: null, start: "2026-11-23T10:50:00",
};

function answer(over: Partial<QueueAnswer> = {}): QueueAnswer {
  return {
    source: "grid",
    fetched_at: 1_700_000_000,
    error: null,
    status: {
      jobs: [pending, running],
      gpus: [{ model: "nvidia_geforce_rtx_4090", free: 5, total: 632 }, { model: "nvidia_rtx_pro_6000", free: 0, total: 80 }],
      fairshare: [{ account: "gpu/ls_lab", fairshare: 0.880835 }],
      warnings: [],
    },
    ...over,
  };
}

const share = () => [{ source: "grid", fetched_at: 1, error: null, text: "The ls_lab share contains 272 CPU cores, 960 GiB of system RAM, and 34 GPUs." }];

function show(queue: () => unknown = () => [answer()], runs: unknown[] = [], shares: () => unknown = share) {
  const api = fakeApi({ ...baseRoutes(), "/cluster": queue, "/cluster/share": shares, "/runs": () => ({ runs }) });
  renderAt("/cluster", { "/cluster": <ClusterPage /> });
  return api;
}

const row = (text: string) => screen.getByText(text).closest("tr")!;

describe("ClusterPage", () => {
  test("lists my jobs, free GPUs, fairshare and the share text", async () => {
    show();
    expect(await screen.findByText("motion-v1-1-rollouts")).toBeTruthy();
    const job = within(row("motion-v1-1-rollouts"));
    expect(job.getByText("1× rtx_4090")).toBeTruthy();
    expect(job.getByText("Priority")).toBeTruthy();
    expect(job.getByText("0:00 / 6:00:00")).toBeTruthy();
    expect(job.getByText(formatStarted("2026-11-23T13:02:52"))).toBeTruthy();
    expect(row("rtx_4090").textContent).toContain("5");
    expect(row("rtx_4090").textContent).toContain("632");
    expect(row("gpu/ls_lab").textContent).toContain("0.88");
    expect(await screen.findByText(/34 GPUs/)).toBeTruthy();
    expect(screen.getByText(/some partitions are only open to their shareholders/)).toBeTruthy();
  });

  test("a failed share request shows its error instead of waiting forever", async () => {
    show(undefined, [], offline);
    expect(await screen.findByText("Could not read the share: Failed to fetch")).toBeTruthy();
    expect(screen.queryByText("Reading the share…")).toBeNull();
  });

  test("a share the host failed to read shows the host's error", async () => {
    show(undefined, [], () => [{ source: "grid", fetched_at: null, error: "ssh: timed out", text: null }]);
    expect(await screen.findByText("Could not read the share: ssh: timed out")).toBeTruthy();
  });

  test("a launcher with no share command shows no Share section", async () => {
    show(undefined, [], () => [{ source: "grid", fetched_at: null, error: null, text: null }]);
    await screen.findByText("motion-v1-1-rollouts");
    await vi.waitFor(() => expect(screen.queryByText("Reading the share…")).toBeNull());
    expect(screen.queryByRole("heading", { name: "Share" })).toBeNull();
    expect(screen.getByRole("heading", { name: "Fairshare" })).toBeTruthy();
  });

  test("reads the share while the request is open", async () => {
    show(undefined, [], () => new Promise(() => {}));
    expect(await screen.findByText("Reading the share…")).toBeTruthy();
  });

  test("a job of a tracked run links to it", async () => {
    show(undefined, [{ ...runRow("grid/push/run-1", "run-1"), job_id: "22044000" }]);
    const link = await screen.findByRole("link", { name: "22044000" });
    expect(link.getAttribute("href")).toBe("/run?id=grid%2Fpush%2Frun-1");
    expect(screen.queryByRole("link", { name: "22045218_[0-24]" })).toBeNull();
  });

  test('shows "No jobs in the queue." when there are none', async () => {
    show(() => [answer({ status: { ...answer().status!, jobs: [] } })]);
    expect(await screen.findByText("No jobs in the queue.")).toBeTruthy();
  });

  test("shows the error and the last good state", async () => {
    show(() => [answer({ error: "ssh: connect to host grid port 22: timed out" })]);
    expect(await screen.findByText(/Could not reach grid: ssh: connect to host grid port 22: timed out/)).toBeTruthy();
    expect(screen.getByText("motion-v1-1-rollouts")).toBeTruthy();
  });

  test("shows a section warning", async () => {
    show(() => [answer({ status: { ...answer().status!, warnings: ["sshare: Unable to contact slurm controller"] } })]);
    expect(await screen.findByText("sshare: Unable to contact slurm controller")).toBeTruthy();
  });

  test("Refresh asks the host for fresh data and shows it", async () => {
    let n = 0;
    const api = show(() => {
      n += 1;
      return [answer({ status: { ...answer().status!, jobs: n === 1 ? [pending] : [pending, running] } })];
    });
    await screen.findByText("motion-v1-1-rollouts");
    expect(screen.queryByText("Push-Gait_gait-base-k1")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(await screen.findByText("Push-Gait_gait-base-k1")).toBeTruthy();
    const asked = api.requests.filter((r) => r.path === "/cluster").map((r) => r.params.get("fresh"));
    expect(asked).toEqual([null, "1"]);
  });

  test("polls every 30 s", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const api = show();
    await screen.findByText("motion-v1-1-rollouts");
    const count = () => api.requests.filter((r) => r.path === "/cluster").length;
    expect(count()).toBe(1);
    await act(() => vi.advanceTimersByTimeAsync(30_000));
    expect(count()).toBe(2);
    expect(screen.getByRole("button", { name: "Refresh" })).toBeTruthy(); // a poll is not a Refresh click
    vi.useRealTimers();
  });
});
