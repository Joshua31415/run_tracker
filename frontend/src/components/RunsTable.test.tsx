// @vitest-environment happy-dom
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, test, vi } from "vitest";
import { queryKeys } from "../api/hooks";
import type { Run } from "../api/types";
import type { ColumnSort } from "../lib/runsTable";
import { DEFAULT_SORT } from "../lib/runsView";
import { fakeApi } from "../test/fakeApi";
import { bareServerInfo, baseRoutes, runRow } from "../test/fixtures";
import { renderAt } from "../test/render";
import { RunsTable } from "./RunsTable";

const RUNS: Run[] = [
  { ...runRow("grid/exp_a/1_alpha", "alpha"), started: "2026-11-18T03:00:00" },
  { ...runRow("local/exp_b/2_beta", "beta"), started: "2026-11-18T02:00:00" },
  { ...runRow("grid/exp_a/3_gamma", "gamma"), started: "2026-11-18T01:00:00" },
];
const [A, B, C] = RUNS.map((r) => r.run_id);
const feedback = { report: () => {}, clear: () => {} };

interface TableProps {
  runs?: Run[];
  initial?: string[];
  showSource?: boolean;
  showExperiment?: boolean;
  initialSorting?: ColumnSort[];
  onDragRuns?: (dragging: boolean) => void;
}

function Table(props: TableProps & { columns?: string[] }) {
  const { runs = RUNS, initial = [], showSource = true, showExperiment = true, initialSorting = DEFAULT_SORT, onDragRuns } = props;
  const { columns = [] } = props;
  const [selected, setSelected] = useState(initial);
  const [sorting, setSorting] = useState<ColumnSort[]>(initialSorting);
  return (
    <>
      <RunsTable
        runs={runs}
        columns={columns}
        labels={new Map()}
        selected={selected}
        onSelectedChange={setSelected}
        sorting={sorting}
        onSortingChange={setSorting}
        feedback={feedback}
        experimentBaselines={new Set()}
        showSource={showSource}
        showExperiment={showExperiment}
        onDragRuns={onDragRuns}
      />
      <output data-testid="selected">{selected.join(" ")}</output>
    </>
  );
}

function show(initial?: string[], props: Omit<TableProps, "initial"> = {}) {
  fakeApi(baseRoutes());
  renderAt("/", { "/": <Table initial={initial} {...props} /> });
}

const headers = () => screen.getAllByRole("columnheader").map((th) => th.textContent);

const selected = () => screen.getByTestId("selected").textContent;
const row = (name: string) => screen.getByRole("link", { name }).closest("tr")!;
/** The cell that holds a row's checkbox. */
const checkboxCell = (name: string) => within(row(name)).getByRole("checkbox").closest("td")!;

describe("RunsTable", () => {
  const withVisualizations = () => show([], { runs: RUNS.map((r) => (r.run_id === A ? { ...r, visualization_count: 3 } : r)) });

  test("the visualization count links to the run's Visualizations tab; a run without any shows a dash", () => {
    withVisualizations();
    const link = within(row("alpha")).getByRole("link", { name: "▶ 3" });
    expect(link.getAttribute("href")).toBe(`/run?id=${encodeURIComponent(A)}&tab=visualizations`);
    expect(within(row("beta")).queryByRole("link", { name: /▶/ })).toBeNull();
    expect(within(row("beta")).getByText("–")).toBeTruthy();
  });

  test("clicking the visualization count opens the run's Visualizations tab", async () => {
    withVisualizations();
    await userEvent.click(within(row("alpha")).getByRole("link", { name: "▶ 3" }));
    expect(screen.getByTestId("location").textContent).toBe(`/run?id=${encodeURIComponent(A)}&tab=visualizations`);
  });

  test("shows each run's source and experiment", () => {
    show();
    expect(within(row("beta")).getByText("local")).toBeTruthy();
    expect(within(row("beta")).getByText("exp_b")).toBeTruthy();
  });

  test("the Source and Project columns can each be left out", () => {
    show([], { showSource: false });
    expect(headers()).not.toContain("Source");
    expect(headers()).toContain("Project");
    expect(within(row("beta")).queryByText("local")).toBeNull();
    cleanup();

    show([], { showExperiment: false });
    expect(headers()).toContain("Source");
    expect(headers()).not.toContain("Project");
    expect(within(row("beta")).queryByText("exp_b")).toBeNull();
  });

  test("sorted by a column that is left out: the default sort", () => {
    show([], { showSource: false, initialSorting: [{ id: "source", desc: false }] });
    const header = screen.getByRole("button", { name: "Started" }).closest("th")!;
    expect(header.getAttribute("aria-sort")).toBe("descending");
    expect(screen.getAllByRole("link").map((a) => a.textContent)).toEqual(["alpha", "beta", "gamma"]);
  });

  test("a click on the checkbox cell beside the checkbox toggles that row and keeps the other selected rows", async () => {
    show([A, B]);
    await userEvent.click(checkboxCell("gamma"));
    expect(selected()).toBe(`${A} ${B} ${C}`);
    await userEvent.click(checkboxCell("gamma"));
    expect(selected()).toBe(`${A} ${B}`);
  });

  test("Shift-click on the checkbox cell selects the range", async () => {
    show();
    await userEvent.click(checkboxCell("alpha"));
    fireEvent.click(checkboxCell("gamma"), { shiftKey: true });
    expect(selected()).toBe(`${A} ${B} ${C}`);
  });

  test("a click in the favorite cell beside the star does not change the selection", async () => {
    show([A, B]);
    const star = within(row("gamma")).getByTitle("Add to favorites");
    await userEvent.click(star.closest("td")!);
    expect(selected()).toBe(`${A} ${B}`);
  });

  test("sort headers are buttons, and the sorted column's header has aria-sort", async () => {
    show();
    const header = (name: string) => screen.getByRole("button", { name }).closest("th")!;
    expect(header("Started").getAttribute("aria-sort")).toBe("descending");
    expect(header("Source").getAttribute("aria-sort")).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: "Source" }));
    expect(header("Source").getAttribute("aria-sort")).toBe("ascending");
    expect(header("Started").getAttribute("aria-sort")).toBeNull();
    expect(screen.getAllByRole("link").map((a) => a.textContent)).toEqual(["alpha", "gamma", "beta"]);
  });

  test("a Ctrl-click with text selected on the page still toggles the row; a plain click does not", () => {
    show([A]);
    const text = document.createElement("p");
    text.textContent = "some text";
    document.body.append(text);
    const range = document.createRange();
    range.selectNodeContents(text);
    window.getSelection()!.removeAllRanges();
    window.getSelection()!.addRange(range);
    expect(window.getSelection()!.toString()).toBe("some text");

    const cell = within(row("beta")).getByText("local");
    fireEvent.click(cell);
    expect(selected()).toBe(A);
    fireEvent.click(cell, { ctrlKey: true });
    expect(selected()).toBe(`${A} ${B}`);
    text.remove();
  });

  test("config columns show values as written; scalar columns get 4 significant digits", () => {
    const columns = { "config:agent.gamma": 0.99975, "config:env.size": 12345.678, "scalar:Train/x": 0.123456 };
    const runs = [{ ...RUNS[0], columns }, { ...RUNS[1], columns: { ...columns, "config:agent.gamma": 0.99979 } }, RUNS[2]];
    fakeApi(baseRoutes());
    renderAt("/", {
      "/": (
        <RunsTable
          runs={runs}
          columns={Object.keys(columns)}
          labels={new Map()}
          selected={[]}
          onSelectedChange={() => {}}
          sorting={DEFAULT_SORT}
          onSortingChange={() => {}}
          feedback={feedback}
          experimentBaselines={new Set()}
          showSource
          showExperiment
        />
      ),
    });
    const cells = (name: string) => [...row(name).querySelectorAll("td.num")].map((td) => td.textContent);
    expect(cells("alpha")).toEqual(["100", "–", "0.99975", "12345.678", "0.1235"]);
    expect(cells("beta")).toEqual(["100", "–", "0.99979", "12345.678", "0.1235"]);
    expect(cells("gamma")).toEqual(["100", "–", "–", "–", "–"]);
  });

  test("the Description column shows each run's description, with the full text as its tooltip", () => {
    const text = "Ablation: curriculum off (k = 8)";
    const runs = [{ ...RUNS[0], description: text }, RUNS[1], RUNS[2]];
    fakeApi(baseRoutes());
    renderAt("/", {
      "/": (
        <RunsTable
          runs={runs}
          columns={["description"]}
          labels={new Map()}
          selected={[]}
          onSelectedChange={() => {}}
          sorting={DEFAULT_SORT}
          onSortingChange={() => {}}
          feedback={feedback}
          experimentBaselines={new Set()}
          showSource
          showExperiment
        />
      ),
    });
    expect(screen.getByRole("columnheader", { name: "Description" })).toBeTruthy();
    const cell = within(row("alpha")).getByText(text);
    expect(cell.getAttribute("title")).toBe(text);
    expect(row("beta").textContent).not.toContain("Ablation");
  });
});

describe("RunsTable drag", () => {
  const dataTransfer = () => ({ setData: vi.fn(), setDragImage: vi.fn(), effectAllowed: "", dropEffect: "" });

  test("a selected row drags the selected runs; a row not selected cannot be dragged", () => {
    const onDragRuns = vi.fn();
    show([A, C], { onDragRuns });
    expect(row("alpha").getAttribute("draggable")).toBe("true");
    expect(row("beta").getAttribute("draggable")).toBe("false");
    const data = dataTransfer();
    fireEvent.dragStart(row("gamma"), { dataTransfer: data });
    expect(data.setData).toHaveBeenCalledWith("application/x-tracker-runs", `${A}\n${C}`);
    expect(onDragRuns).toHaveBeenLastCalledWith(true);
    expect(data.setDragImage.mock.calls[0][0].textContent).toBe("2 runs");
    fireEvent.dragEnd(row("gamma"), { dataTransfer: data });
    expect(onDragRuns).toHaveBeenLastCalledWith(false);
    onDragRuns.mockClear();
    fireEvent.dragStart(within(row("beta")).getByRole("link", { name: "beta" }), { dataTransfer: dataTransfer() });
    expect(onDragRuns).not.toHaveBeenCalled(); // a link drag of a row not selected stays the browser's
  });

  test("without onDragRuns no row can be dragged", () => {
    show([A]);
    expect(row("alpha").getAttribute("draggable")).toBe("false");
  });
});

describe("RunsTable: the install's words", () => {
  const headerTitles = () => [...document.querySelectorAll("thead th")].map((th) => th.textContent);
  /** The table of `runs` once the install's capabilities (`info`, else the current install's) have loaded. */
  async function showWith(runs: Run[], routes = {}, columns: string[] = []) {
    fakeApi({ ...baseRoutes(), ...routes });
    const { client } = renderAt("/", { "/": <Table runs={runs} columns={columns} /> });
    await waitFor(() => expect(client.getQueryData(queryKeys.serverInfo)).toBeDefined());
  }
  const timedOut = (id: string) => ({ ...runRow(id, id), status: "timeout" as const });

  test("the current install: the step column is Iteration, a timeout names Slurm", async () => {
    await showWith([timedOut("grid/e/1")]);
    expect(headerTitles()).toContain("Iteration");
    expect(screen.getByText("timed out").closest("[title]")!.getAttribute("title")).toMatch(/^Slurm ended the job/);
  });

  test("another run format names its step; a source without a launcher names no job system", async () => {
    await showWith([timedOut("local/e/1")], { "/server/info": () => bareServerInfo("epoch") });
    expect(headerTitles()).toContain("Epoch");
    expect(headerTitles()).not.toContain("Iteration");
    expect(screen.getByText("timed out").closest("[title]")!.getAttribute("title")).toMatch(/^The scheduler ended the job/);
  });

  test("runs of sources with different step words share the heading Step", async () => {
    const info = bareServerInfo("epoch");
    info.sources.push({ ...info.sources[0], name: "grid", step: "iteration" });
    await showWith([runRow("local/e/1", "a"), runRow("grid/e/2", "b")], { "/server/info": () => info });
    expect(headerTitles()).toContain("Step");
  });

  test("the sweep column's tooltip names no launcher", async () => {
    await showWith(RUNS, {}, ["sweep"]);
    const title = screen.getByRole("button", { name: /^Sweep/ }).getAttribute("title");
    expect(title).toBe("The sweep the run was submitted in, or the one set by hand");
  });
});

