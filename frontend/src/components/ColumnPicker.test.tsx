// @vitest-environment happy-dom
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { act, useState } from "react";
import { describe, expect, test } from "vitest";
import { fakeApi, HttpError, type Routes } from "../test/fakeApi";
import { baseRoutes, describeStatus } from "../test/fixtures";
import { renderAt } from "../test/render";
import { ColumnPicker } from "./ColumnPicker";

function Picker({ experiment }: { experiment?: string }) {
  const [columns, setColumns] = useState<string[]>([]);
  const toggle = (c: string) => setColumns((cs) => (cs.includes(c) ? cs.filter((x) => x !== c) : [...cs, c]));
  return (
    <>
      <ColumnPicker columns={columns} onToggle={toggle} experiment={experiment} />
      <output data-testid="columns">{columns.join(" ")}</output>
    </>
  );
}

const keys = () => ({ config_keys: ["agent.lr", "env.seed"], scalar_tags: ["Train/mean_reward"] });

async function open(routes: Routes, experiment?: string) {
  const api = fakeApi({ ...baseRoutes(), "/keys": keys, ...routes });
  renderAt("/", { "/": <Picker experiment={experiment} /> });
  await userEvent.click(screen.getByRole("button", { name: "Columns ▾" }));
  return api;
}

const columns = () => screen.getByTestId("columns").textContent;
const section = (heading: string) => screen.getByRole("group", { name: new RegExp(`^${heading}`) });

describe("ColumnPicker", () => {
  test('"Shown" names the columns as the table headers do, with the column ID as the tooltip', async () => {
    await open({ "/keys/varying": () => ({ config_keys: [] }) });
    const scalars = await screen.findByRole("group", { name: /^Scalars/ });
    await userEvent.selectOptions(within(scalars).getByRole("combobox", { name: "Value of Train/mean_reward" }), "mean");
    await userEvent.click(within(scalars).getByRole("checkbox", { name: "Train/mean_reward" }));
    expect(columns()).toBe("scalar_mean:Train/mean_reward");

    const shown = screen.getByRole("checkbox", { name: "mean100 Train/mean_reward" });
    expect(shown.closest("label")?.title).toBe("scalar_mean:Train/mean_reward");
    expect(screen.queryByRole("checkbox", { name: "scalar_mean:Train/mean_reward" })).toBeNull();
  });

  test("a scalar is added as its latest value by default, or as the chosen statistic", async () => {
    await open({ "/keys/varying": () => ({ config_keys: [] }) });
    const scalars = await screen.findByRole("group", { name: /^Scalars/ });
    const choice = within(scalars).getByRole<HTMLSelectElement>("combobox", { name: "Value of Train/mean_reward" });
    expect([...choice.options].map((o) => o.textContent)).toEqual(["Latest", "Max", "Min", "Mean of last 100"]); // as in the summary
    await userEvent.click(within(scalars).getByRole("checkbox", { name: "Train/mean_reward" }));
    expect(columns()).toBe("scalar:Train/mean_reward");

    await userEvent.selectOptions(within(scalars).getByRole("combobox", { name: "Value of Train/mean_reward" }), "max");
    expect((within(scalars).getByRole("checkbox", { name: "Train/mean_reward" }) as HTMLInputElement).checked).toBe(false);
    await userEvent.click(within(scalars).getByRole("checkbox", { name: "Train/mean_reward" }));
    expect(columns()).toBe("scalar:Train/mean_reward scalar_max:Train/mean_reward");

    for (const choice of ["min", "mean"]) {
      await userEvent.selectOptions(within(scalars).getByRole("combobox"), choice);
      await userEvent.click(within(scalars).getByRole("checkbox", { name: "Train/mean_reward" }));
    }
    expect(columns()).toBe(
      "scalar:Train/mean_reward scalar_max:Train/mean_reward scalar_min:Train/mean_reward scalar_mean:Train/mean_reward",
    );
  });

  test('"Differ between runs" lists the keys that vary in the selected experiment, as config columns', async () => {
    const api = await open({ "/keys/varying": () => ({ config_keys: ["env.seed"] }) }, "exp_a");
    const varying = await screen.findByRole("group", { name: /^Differ between runs/ });
    expect(api.requests.find((r) => r.path === "/keys/varying")?.params.get("experiment")).toBe("exp_a");
    await userEvent.click(within(varying).getByRole("checkbox", { name: "env.seed" }));
    expect(columns()).toBe("config:env.seed");
    expect((within(section("Config")).getByRole("checkbox", { name: "env.seed" }) as HTMLInputElement).checked).toBe(true);
  });

  test("without a selected experiment, the keys that vary among all runs", async () => {
    const api = await open({ "/keys/varying": () => ({ config_keys: ["agent.lr"] }) });
    await screen.findByRole("group", { name: /^Differ between runs/ });
    expect(api.requests.find((r) => r.path === "/keys/varying")?.params.has("experiment")).toBe(false);
  });

  test('a failed answer of the varying keys leaves out "Differ between runs" only', async () => {
    await open({
      "/keys/varying": () => {
        throw new HttpError(404, "Not Found");
      },
    });
    await screen.findByRole("group", { name: /^Config/ });
    expect(screen.queryByRole("group", { name: /^Differ between runs/ })).toBeNull();
    expect(screen.queryByText(/Could not load/)).toBeNull();
  });

  test("the filter field is labelled and narrows every list", async () => {
    await open({ "/keys/varying": () => ({ config_keys: ["agent.lr", "env.seed"] }) });
    await screen.findByRole("group", { name: /^Differ between runs/ });
    await userEvent.type(screen.getByRole("textbox", { name: "Filter keys" }), "seed");
    expect(within(section("Differ between runs")).queryByRole("checkbox", { name: "agent.lr" })).toBeNull();
    expect(within(section("Config")).queryByRole("checkbox", { name: "agent.lr" })).toBeNull();
    expect(within(section("Config")).getByRole("checkbox", { name: "env.seed" })).toBeTruthy();
  });

  test('"Other" offers the run descriptions above the scalars, when descriptions are on', async () => {
    await open({ "/keys/varying": () => ({ config_keys: [] }) });
    const other = await screen.findByRole("group", { name: /^Other/ });
    const groups = screen.getAllByRole("group").map((g) => g.querySelector("h5")?.firstChild?.textContent?.trim());
    expect(groups.indexOf("Other")).toBe(groups.indexOf("Scalars") - 1);
    await userEvent.click(within(other).getByRole("checkbox", { name: "Description (by Claude)" }));
    expect(columns()).toBe("description");
    expect((screen.getByRole("checkbox", { name: "Description" }) as HTMLInputElement).checked).toBe(true); // "Shown"
  });

  test('"Other" offers Sweep, and Description only when descriptions are on', async () => {
    const api = await open({
      "/keys/varying": () => ({ config_keys: [] }),
      "/describe/status": () => describeStatus({ enabled: false }),
    });
    await screen.findByRole("group", { name: /^Config/ });
    await waitFor(() => expect(api.requests.some((r) => r.path === "/describe/status")).toBe(true));
    await act(() => new Promise((resolve) => setTimeout(resolve, 20))); // the answer is shown
    const other = within(screen.getByRole("group", { name: /^Other/ }));
    expect(other.getByRole("checkbox", { name: "Sweep" })).toBeTruthy();
    expect(other.queryByRole("checkbox", { name: /Description/ })).toBeNull();
  });
});
