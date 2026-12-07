// @vitest-environment happy-dom
import { fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useNavigate } from "react-router-dom";
import { describe, expect, test } from "vitest";
import { styleFor } from "../lib/colors";
import { fakeApi, type Request } from "../test/fakeApi";
import { baseRoutes, runRow } from "../test/fixtures";
import { renderAt } from "../test/render";
import { CompareSummary } from "./CompareSummary";

const A = "grid/exp/run-a";
const B = "grid/exp/run-b";
const C = "local/exp/run-c";
const OTHER = "grid/exp/not-compared";
const REWARD = "Train/mean_reward";
const LOSS = "Loss/value";

/** The compared runs, in the page's order. */
const RUNS = [
  { run: { run_id: A }, style: styleFor(0), label: "alpha" },
  { run: { run_id: B }, style: styleFor(1), label: "beta" },
  { run: { run_id: C }, style: styleFor(2), label: "gamma" },
];

/** Each run's mean of the last 100 points per curve; beta has no loss. The max is 100 more. */
const MEANS: Record<string, Record<string, number>> = {
  [A]: { [REWARD]: 12.3456789, [LOSS]: 0.5 },
  [B]: { [REWARD]: 20 },
  [C]: { [REWARD]: 3.14159, [LOSS]: 0.25 },
  [OTHER]: { [REWARD]: 99 },
};

/** `GET /runs`: every run, with the value of each requested `scalar_mean:` or `scalar_max:` column. */
const runs = ({ params }: Request) => ({
  runs: Object.entries(MEANS).map(([id, means]) => {
    const columns: Record<string, unknown> = {};
    for (const column of params.getAll("columns")) {
      const [kind, tag] = column.split(/:(.*)/);
      const mean = means[tag];
      columns[column] = mean === undefined ? null : kind === "scalar_max" ? mean + 100 : kind === "scalar_mean" ? mean : null;
    }
    return { ...runRow(id, id), columns };
  }),
});

/** A "Back" button, as the browser's. */
function BackButton() {
  const navigate = useNavigate();
  return <button onClick={() => navigate(-1)}>Back</button>;
}

function show(
  tags: string[],
  url = "/compare?ids=a",
  hidden?: ReadonlySet<string>,
  onToggleHidden?: (runId: string, alt: boolean) => void,
  onSetHidden?: (runIds: string[]) => void,
) {
  const api = fakeApi({ ...baseRoutes(), "/runs": runs });
  renderAt(url, {
    "/compare": (
      <>
        <CompareSummary runs={RUNS} tags={tags} hidden={hidden} onToggleHidden={onToggleHidden} onSetHidden={onSetHidden} />
        <BackButton />
      </>
    ),
  });
  return api;
}

const heads = () => screen.getAllByRole("columnheader").map((th) => th.textContent);
const bodyRows = () => screen.getAllByRole("row").slice(1);
const cells = () => bodyRows().map((row) => within(row).getAllByRole("cell").map((td) => td.textContent));
const labels = () => cells().map((row) => row[0]);
const location = () => screen.getByTestId("location").textContent;
const runsColumns = (api: ReturnType<typeof fakeApi>) =>
  api.requests.filter((r) => r.path === "/runs").map((r) => r.params.getAll("columns"));
const statSelect = () => screen.getByRole<HTMLSelectElement>("combobox", { name: "Value" });

describe("CompareSummary", () => {
  test("one row per compared run (dot and label, in the page's order), one column per curve; 4 significant digits, a dash without a value", async () => {
    const api = show([REWARD, LOSS]);
    await screen.findByRole("cell", { name: "12.35" });
    expect(heads()).toEqual(["Run", REWARD, LOSS]);
    expect(cells()).toEqual([
      ["alpha", "12.35", "0.5"],
      ["beta", "20", "–"],
      ["gamma", "3.142", "0.25"],
    ]);
    for (const row of bodyRows()) expect(row.querySelector(".color-dot")).not.toBeNull();
    expect(runsColumns(api)).toEqual([[`scalar_mean:${REWARD}`, `scalar_mean:${LOSS}`]]);
  });

  test('the value selector lists the kinds; a choice asks for its columns and writes "stat=" without a new history entry', async () => {
    const api = show([REWARD, LOSS]);
    await screen.findByRole("cell", { name: "12.35" });
    expect(within(statSelect()).getAllByRole("option").map((o) => o.textContent)).toEqual([
      "Latest",
      "Max",
      "Min",
      "Mean of last 100",
    ]);
    expect(statSelect().value).toBe("mean");

    await userEvent.selectOptions(statSelect(), "max");
    expect(await screen.findByRole("cell", { name: "112.3" })).toBeTruthy();
    expect(location()).toBe("/compare?ids=a&stat=max");
    expect(runsColumns(api).at(-1)).toEqual([`scalar_max:${REWARD}`, `scalar_max:${LOSS}`]);

    await userEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(location()).toBe("/compare?ids=a&stat=max");

    await userEvent.selectOptions(statSelect(), "mean");
    expect(location()).toBe("/compare?ids=a");
  });

  test("while the values of another kind load, the previous table stays", async () => {
    const api = show([REWARD]);
    await screen.findByRole("cell", { name: "12.35" });
    let answer = () => {};
    const answered = new Promise<void>((resolve) => (answer = resolve));
    api.routes["/runs"] = async (request: Request) => {
      await answered;
      return runs(request);
    };

    await userEvent.selectOptions(statSelect(), "max");
    expect(cells()).toEqual([["alpha", "12.35"], ["beta", "20"], ["gamma", "3.142"]]);
    answer();
    expect(await screen.findByRole("cell", { name: "112.3" })).toBeTruthy();
    expect(cells()).toEqual([["alpha", "112.3"], ["beta", "120"], ["gamma", "103.1"]]);
  });

  test('"stat=" in the URL picks the value kind', async () => {
    const api = show([REWARD], "/compare?ids=a&stat=max");
    expect(await screen.findByRole("cell", { name: "112.3" })).toBeTruthy();
    expect(statSelect().value).toBe("max");
    expect(runsColumns(api)).toEqual([[`scalar_max:${REWARD}`]]);
  });

  test('a column head sorts descending, again ascending; runs without a value stay last; "Run" goes back to the page\'s order', async () => {
    show([REWARD, LOSS]);
    await screen.findByRole("cell", { name: "12.35" });
    const head = (name: string) => screen.getByRole("button", { name });
    const sortOf = (name: string) => head(name).closest("th")?.getAttribute("aria-sort");

    await userEvent.click(head(REWARD));
    expect(labels()).toEqual(["beta", "alpha", "gamma"]);
    expect(sortOf(REWARD)).toBe("descending");
    await userEvent.click(head(REWARD));
    expect(labels()).toEqual(["gamma", "alpha", "beta"]);
    expect(sortOf(REWARD)).toBe("ascending");

    await userEvent.click(head(LOSS));
    expect(labels()).toEqual(["alpha", "gamma", "beta"]);
    expect(sortOf(LOSS)).toBe("descending");
    expect(sortOf(REWARD)).toBeNull();
    await userEvent.click(head(LOSS));
    expect(labels()).toEqual(["gamma", "alpha", "beta"]);

    await userEvent.click(head("Run"));
    expect(labels()).toEqual(["alpha", "beta", "gamma"]);
    expect(sortOf(LOSS)).toBeNull();
  });

  test("with no curve shown, it asks for one and does not load the runs", async () => {
    const api = show([]);
    expect(await screen.findByText("Add a curve to see its values here.")).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
    expect(runsColumns(api)).toEqual([]);
  });

  test("a hidden run's row is dimmed, not removed", async () => {
    show([REWARD], "/compare?ids=a", new Set([B]));
    await screen.findByRole("cell", { name: "12.35" });
    expect(labels()).toEqual(["alpha", "beta", "gamma"]);
    expect(bodyRows().map((row) => row.classList.contains("compare-summary-hidden"))).toEqual([false, true, false]);
  });

  test("without onToggleHidden, the rows are plain text", async () => {
    show([REWARD]);
    await screen.findByRole("cell", { name: "12.35" });
    expect(screen.queryByRole("button", { name: /in the charts/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Show all" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Hide all" })).toBeNull();
    expect(bodyRows()[0].title).toBe("");
  });

  test("a click on a row or its run name toggles that run; Alt-click is passed on", async () => {
    const clicks: [string, boolean][] = [];
    show([REWARD], "/compare?ids=a", new Set([B]), (id, alt) => clicks.push([id, alt]));
    const cell = await screen.findByRole("cell", { name: "12.35" });
    const beta = screen.getByRole("button", { name: "Hide beta in the charts" });
    expect(beta.getAttribute("aria-pressed")).toBe("true");
    expect(bodyRows()[0].title).toBe("Hide in the charts (Alt-click: show only this run)");
    expect(bodyRows()[1].title).toBe("Show in the charts (Alt-click: show only this run)");
    expect(labels()).toEqual(["alpha", "beta", "gamma"]);

    await userEvent.click(cell);
    await userEvent.click(beta);
    fireEvent.click(screen.getByRole("cell", { name: "3.142" }), { altKey: true });
    expect(clicks).toEqual([
      [A, false],
      [B, false],
      [C, true],
    ]);
  });

  test("Show all shows every run and Hide all hides every run", async () => {
    const sets: string[][] = [];
    const showAll = () => screen.getByRole<HTMLButtonElement>("button", { name: "Show all" });
    const hideAll = () => screen.getByRole<HTMLButtonElement>("button", { name: "Hide all" });

    show([REWARD], "/compare?ids=a", new Set([B]), undefined, (ids) => sets.push(ids));
    await screen.findByRole("cell", { name: "12.35" });
    expect([showAll().disabled, hideAll().disabled]).toEqual([false, false]);
    await userEvent.click(showAll());
    await userEvent.click(hideAll());
    expect(sets).toEqual([[], [A, B, C]]);
  });

  test("with no run hidden, Show all is disabled", async () => {
    show([], "/compare?ids=a", new Set(), undefined, () => {});
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Show all" }).disabled).toBe(true);
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Hide all" }).disabled).toBe(false);
  });

  test("with every run hidden, Hide all is disabled", async () => {
    show([], "/compare?ids=a", new Set([A, B, C]), undefined, () => {});
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Show all" }).disabled).toBe(false);
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Hide all" }).disabled).toBe(true);
  });
});
