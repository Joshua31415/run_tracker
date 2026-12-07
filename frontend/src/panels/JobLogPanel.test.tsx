// @vitest-environment happy-dom
import { screen } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { fakeApi } from "../test/fakeApi";
import { baseRoutes } from "../test/fixtures";
import { renderAt } from "../test/render";
import { JobLogPanel } from "./JobLogPanel";

const ID = "grid/exp/run-1";

describe("JobLogPanel", () => {
  test("a run whose job is known but whose log is not mirrored says so", async () => {
    fakeApi({ ...baseRoutes(), "/run/job_log": () => ({ job_id: null, text: "" }) });
    renderAt("/", { "/": <JobLogPanel runId={ID} jobId="21411469" label="Slurm" /> });
    expect(await screen.findByText("The log of job 21411469 is not in the mirror.")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Slurm log · job 21411469" })).toBeTruthy();
  });

  test("a run without a job: no log matched", async () => {
    fakeApi({ ...baseRoutes(), "/run/job_log": () => ({ job_id: null, text: "" }) });
    renderAt("/", { "/": <JobLogPanel runId={ID} jobId={null} label="Slurm" /> });
    expect(await screen.findByText("No Slurm log matched this run")).toBeTruthy();
  });

  test("a matched log is shown", async () => {
    fakeApi({ ...baseRoutes(), "/run/job_log": () => ({ job_id: "77", text: "line 1\nline 2" }) });
    renderAt("/", { "/": <JobLogPanel runId={ID} jobId={null} label="Slurm" /> });
    expect((await screen.findByText(/line 2/)).textContent).toBe("line 1\nline 2");
    expect(screen.getByRole("heading", { name: "Slurm log · job 77" })).toBeTruthy();
  });

  test("the title and the empty text use the source's name for its job system", async () => {
    fakeApi({ ...baseRoutes(), "/run/job_log": () => ({ job_id: null, text: "" }) });
    renderAt("/", { "/": <JobLogPanel runId={ID} jobId={null} label="PBS" /> });
    expect(await screen.findByText("No PBS log matched this run")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "PBS log" })).toBeTruthy();
    expect(screen.queryByText(/Slurm/)).toBeNull();
  });
});
