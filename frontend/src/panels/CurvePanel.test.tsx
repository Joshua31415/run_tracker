// @vitest-environment happy-dom
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test, vi } from "vitest";
import { chartGroup } from "../lib/chartSync";
import type { CurveSeries } from "../lib/curveData";
import "../test/render";
import { CurvePanel } from "./CurvePanel";

// uPlot cannot draw in happy-dom (no canvas), so these tests stay with charts that show no lines.
const series = (values: (number | null)[]): CurveSeries[] => [
  { runId: "r", label: "r", color: "#2f7fd8", steps: values.map((_, i) => i), wallTimes: values.map(() => NaN), values },
];

describe("CurvePanel", () => {
  test("log y without a value above zero says why the chart is empty", () => {
    render(<CurvePanel tag="Loss/value" series={series([0, -2, null])} smoothing={0} xAxis="step" logY pinned={false} />);
    expect(screen.getByText("No positive values to show on a log axis.")).toBeTruthy();
  });

  test("a run without points has no data", () => {
    render(<CurvePanel tag="Loss/value" series={series([])} smoothing={0.6} xAxis="step" logY={false} pinned={false} />);
    expect(screen.getByText("No data")).toBeTruthy();
  });

  test("the title's tooltip names the tag and says how to reset the zoom", () => {
    render(<CurvePanel tag="Loss/value" series={series([])} smoothing={0} xAxis="step" logY={false} pinned={false} />);
    expect(screen.getByText("Loss/value").title).toMatch(/^Loss\/value\n.*double-click.*reset/i);
  });

  test("the × calls onRemove; without onRemove there is none", async () => {
    const onRemove = vi.fn();
    const { rerender } = render(
      <CurvePanel tag="Loss/value" series={series([])} smoothing={0} xAxis="step" logY={false} pinned={false} onRemove={onRemove} />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Remove the chart Loss/value" }));
    expect(onRemove).toHaveBeenCalledTimes(1);
    rerender(<CurvePanel tag="Loss/value" series={series([])} smoothing={0} xAxis="step" logY={false} pinned={false} />);
    expect(screen.queryByRole("button", { name: "Remove the chart Loss/value" })).toBeNull();
  });

  test("Reset zoom shows while the group is zoomed on this x axis kind and resets it", async () => {
    const group = chartGroup();
    const link = group.join({ showCursorAt: () => {}, showXRange: () => {}, showAllX: () => {} }, "step");
    render(<CurvePanel tag="Loss/value" series={series([])} smoothing={0} xAxis="step" logY={false} pinned={false} group={group} />);
    expect(screen.queryByRole("button", { name: "Reset zoom" })).toBeNull();
    act(() => link.zoomed({ min: 1, max: 2 }));
    await userEvent.click(screen.getByRole("button", { name: "Reset zoom" }));
    expect(group.isZoomed("step")).toBe(false);
    expect(screen.queryByRole("button", { name: "Reset zoom" })).toBeNull();
  });
});
