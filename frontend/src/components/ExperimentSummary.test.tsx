// @vitest-environment happy-dom
import { screen, waitFor } from "@testing-library/react";
import { act, useState } from "react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test, vi } from "vitest";
import { useErrorLine } from "../lib/feedback";
import { formatUnixTime } from "../lib/format";
import { fakeApi, HttpError, type Routes } from "../test/fakeApi";
import { describeStatus, experimentDescription } from "../test/fixtures";
import { renderAt } from "../test/render";
import { ErrorLine } from "./ErrorLine";
import { ExperimentSummary } from "./ExperimentSummary";

const NAME = "g1_push_mode_discovery";

/** The summary with the page's error line, as on the runs page. */
function Page() {
  const feedback = useErrorLine();
  return (
    <>
      <ErrorLine error={feedback.error} onDismiss={feedback.clear} />
      <ExperimentSummary experiment={NAME} runCount={12} feedback={feedback} />
    </>
  );
}

function show(routes: Routes) {
  const api = fakeApi({
    "/describe/status": () => describeStatus(),
    "/experiment_description": () => experimentDescription(NAME, { summary: "Grid over k and λ.\nGrid launched twice." }),
    ...routes,
  });
  renderAt("/", { "/": <Page /> });
  return api;
}

describe("ExperimentSummary", () => {
  test("shows the project's name, its summary and who wrote it when", async () => {
    const api = show({});
    expect(await screen.findByText(/Grid over k and λ/)).toBeTruthy();
    expect(screen.getByRole("heading", { name: NAME })).toBeTruthy();
    const written = formatUnixTime(experimentDescription(NAME).generated_at);
    expect(screen.getByText(`Written by Claude (opus), ${written}`)).toBeTruthy();
    expect(api.requests.find((r) => r.path === "/experiment_description")?.params.get("experiment")).toBe(NAME);
  });

  test('"Writing descriptions…" while this project is being described', async () => {
    show({ "/describe/status": () => describeStatus({ running: true, experiment: NAME }) });
    expect(await screen.findByText("Writing descriptions…")).toBeTruthy();
    expect(screen.queryByText(/Written by Claude/)).toBeNull();
  });

  test("not while another project is being described", async () => {
    show({ "/describe/status": () => describeStatus({ running: true, experiment: "other" }) });
    expect(await screen.findByText(/Written by Claude/)).toBeTruthy();
    expect(screen.queryByText("Writing descriptions…")).toBeNull();
  });

  test("the last attempt's error, under the summary", async () => {
    show({
      "/experiment_description": () =>
        experimentDescription(NAME, { summary: "Grid over k and λ.", error: "claude exited with code 1" }),
    });
    expect(await screen.findByText("Last attempt failed: claude exited with code 1")).toBeTruthy();
    expect(screen.getByText("Grid over k and λ.")).toBeTruthy();
  });

  test('"No description yet." when there is none (404)', async () => {
    show({
      "/experiment_description": () => {
        throw new HttpError(404, `no description for project '${NAME}'`);
      },
    });
    expect(await screen.findByText("No description yet.")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  test("nothing when descriptions are off", async () => {
    const api = show({ "/describe/status": () => describeStatus({ enabled: false }) });
    await waitFor(() => expect(api.requests.some((r) => r.path === "/describe/status")).toBe(true));
    await act(() => new Promise((resolve) => setTimeout(resolve, 20))); // the answer is shown
    expect(screen.queryByRole("heading", { name: NAME })).toBeNull();
    expect(screen.queryByText(/Grid over/)).toBeNull();
  });

  test("Regenerate asks first, then starts writing the project's descriptions again", async () => {
    const confirm = vi.fn(() => true);
    vi.stubGlobal("confirm", confirm);
    const api = show({ "POST /experiment_description/regenerate": () => ({ started: true }) });
    await screen.findByText(/Grid over k and λ/);
    await userEvent.click(screen.getByRole("button", { name: "Regenerate" }));
    expect(confirm).toHaveBeenCalledWith(`Rewrite the summary and all 12 run descriptions of the project ${NAME}?`);
    await waitFor(() =>
      expect(api.requests.find((r) => r.method === "POST")?.body).toEqual({ experiment: NAME }),
    );
  });

  test("Regenerate does nothing when not confirmed", async () => {
    vi.stubGlobal("confirm", vi.fn(() => false));
    const api = show({ "POST /experiment_description/regenerate": () => ({ started: true }) });
    await screen.findByText(/Grid over k and λ/);
    await userEvent.click(screen.getByRole("button", { name: "Regenerate" }));
    expect(api.requests.some((r) => r.method === "POST")).toBe(false);
  });

  test("a refused Regenerate shows the server's message in the page's error line", async () => {
    vi.stubGlobal("confirm", vi.fn(() => true));
    show({
      "POST /experiment_description/regenerate": () => {
        throw new HttpError(409, "Descriptions are being written; try again when done.");
      },
    });
    await screen.findByText(/Grid over k and λ/);
    await userEvent.click(screen.getByRole("button", { name: "Regenerate" }));
    expect(await screen.findByText("Descriptions are being written; try again when done.")).toBeTruthy();
  });

  test("a dismissed error is dismissed for its project only", async () => {
    fakeApi({
      "/describe/status": () => describeStatus(),
      "/experiment_description": (r) =>
        experimentDescription(r.params.get("experiment")!, { error: `${r.params.get("experiment")} failed` }),
    });
    function Switching() {
      const [experiment, setExperiment] = useState("a");
      return (
        <>
          <button onClick={() => setExperiment("b")}>Show b</button>
          <ExperimentSummary experiment={experiment} runCount={1} feedback={{ report: () => {}, clear: () => {} }} />
        </>
      );
    }
    renderAt("/", { "/": <Switching /> });
    await screen.findByText("Last attempt failed: a failed");
    await userEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText("Last attempt failed: a failed")).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: "Show b" }));
    expect(await screen.findByText("Last attempt failed: b failed")).toBeTruthy(); // same attempted_at as a's
  });
});
