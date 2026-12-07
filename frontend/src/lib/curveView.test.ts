// @vitest-environment happy-dom
import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, test } from "vitest";
import { DEFAULT_CURVE_VIEW, defaultOpenSections, matchesCurveFilter, storedCurveView, useCurveView } from "./curveView";

beforeEach(() => storedCurveView.set(DEFAULT_CURVE_VIEW));

describe("useCurveView", () => {
  test("the controls, open sections and filter are kept for the tab and read back for another run", () => {
    const first = renderHook(() => useCurveView());
    act(() => first.result.current[1]({ smoothing: 0.9, xAxis: "time", logY: true }));
    act(() => first.result.current[1]({ open: ["Loss", "Train"] }));
    act(() => first.result.current[1]({ filter: "reward" }));
    first.unmount();

    const other = renderHook(() => useCurveView()); // the page of another run
    expect(other.result.current[0]).toEqual({ smoothing: 0.9, xAxis: "time", logY: true, open: ["Loss", "Train"], filter: "reward" });
    expect(JSON.parse(sessionStorage.getItem("tracker.curveView")!)).toEqual(other.result.current[0]);
  });

  test("starts from the defaults", () => {
    const { result } = renderHook(() => useCurveView());
    expect(result.current[0]).toEqual({ smoothing: 0.6, xAxis: "step", logY: false, open: null, filter: "" });
  });
});

describe("matchesCurveFilter", () => {
  test("every word must occur in the name, ignoring case", () => {
    expect(matchesCurveFilter("Loss/value", "loss val")).toBe(true);
    expect(matchesCurveFilter("Loss/value", "val LOSS")).toBe(true);
    expect(matchesCurveFilter("Loss/value", "loss reward")).toBe(false);
  });

  test("an empty filter matches everything", () => {
    expect(matchesCurveFilter("Loss/value", "  ")).toBe(true);
  });
});

describe("defaultOpenSections", () => {
  const sections = [
    { prefix: "Loss", tags: ["Loss/value", "Loss/surrogate"] },
    { prefix: "Train", tags: ["Train/mean_reward"] },
    { prefix: "Policy", tags: ["Policy/mean_noise_std"] },
  ];

  test("the sections with a pinned curve", () => {
    expect(defaultOpenSections(sections, ["Policy/mean_noise_std", "Loss/value", "Other/x"])).toEqual(["Loss", "Policy"]);
  });

  test('without pinned curves here: "Train", else the first section', () => {
    expect(defaultOpenSections(sections, ["Other/x"])).toEqual(["Train"]);
    expect(defaultOpenSections(sections.filter((s) => s.prefix !== "Train"), [])).toEqual(["Loss"]);
    expect(defaultOpenSections([], [])).toEqual([]);
  });
});
