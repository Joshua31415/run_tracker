import { describe, expect, test } from "vitest";
import { chartGroup, type ChartGroup, type ChartLink, type XRange } from "./chartSync";

/** A chart that records what the group did to it and, as uPlot does, reports its cursor and
 * range changes back through its link, also those the group caused. */
function fakeChart(group: ChartGroup, xAxis: "step" | "time" = "step") {
  const calls: unknown[] = [];
  let link: ChartLink | null = null;
  link = group.join(
    {
      showCursorAt: (x) => {
        calls.push(["cursor", x]);
        link?.cursorMoved(x);
      },
      showXRange: (range) => {
        calls.push(["range", range]);
        link?.zoomed(range);
      },
      showAllX: () => {
        calls.push(["all"]);
        link?.zoomReset();
      },
    },
    xAxis,
  );
  return { calls, link };
}

const R: XRange = { min: 10, max: 20 };

describe("chartGroup", () => {
  test("moving the cursor on one chart shows it at the same x on the others, not on itself", () => {
    const group = chartGroup();
    const a = fakeChart(group);
    const b = fakeChart(group);
    const c = fakeChart(group);
    a.link.cursorMoved(42);
    expect(a.calls).toEqual([]);
    expect(b.calls).toEqual([["cursor", 42]]);
    expect(c.calls).toEqual([["cursor", 42]]);

    a.link.cursorMoved(null); // the pointer left the chart
    expect(b.calls).toEqual([
      ["cursor", 42],
      ["cursor", null],
    ]);
  });

  test("a chart with another x axis kind is not in the group", () => {
    const group = chartGroup();
    const step = fakeChart(group, "step");
    const time = fakeChart(group, "time");
    step.link.cursorMoved(5);
    step.link.zoomed(R);
    expect(time.calls).toEqual([]);
    time.link.cursorMoved(7);
    expect(step.calls).toEqual([]);
    expect(time.link.range()).toBeNull();
  });

  test("a zoom on one chart sets the same x range on the others once; their own range events do not echo back", () => {
    const group = chartGroup();
    const a = fakeChart(group);
    const b = fakeChart(group);
    const c = fakeChart(group);
    a.link.zoomed(R);
    expect(a.calls).toEqual([]);
    expect(b.calls).toEqual([["range", R]]);
    expect(c.calls).toEqual([["range", R]]);
    expect(b.link.range()).toEqual(R);
  });

  test("a reset on one chart resets all others and forgets the zoom", () => {
    const group = chartGroup();
    const a = fakeChart(group);
    const b = fakeChart(group);
    a.link.zoomed(R);
    b.link.zoomReset();
    expect(a.calls).toEqual([["all"]]);
    expect(b.calls).toEqual([["range", R]]);
    expect(a.link.range()).toBeNull();
  });

  test("a chart that leaves (unmounts) is no longer told anything", () => {
    const group = chartGroup();
    const a = fakeChart(group);
    const b = fakeChart(group);
    b.link.leave();
    a.link.cursorMoved(3);
    a.link.zoomed(R);
    a.link.zoomReset();
    expect(b.calls).toEqual([]);
  });

  test("a chart that joins later (drawn again for new smoothing) gets the group's zoom", () => {
    const group = chartGroup();
    const a = fakeChart(group);
    a.link.zoomed(R);
    a.link.leave();
    const again = fakeChart(group);
    expect(again.calls).toEqual([["range", R]]);
    expect(again.link.range()).toEqual(R);
  });

  test("a chart drawn for another x axis kind makes the group forget the zoom", () => {
    const group = chartGroup();
    const a = fakeChart(group, "step");
    a.link.zoomed(R);
    a.link.leave();
    expect(fakeChart(group, "time").calls).toEqual([]);
    expect(fakeChart(group, "step").calls).toEqual([]);
  });

  test("resetZoom shows all of x on every chart, the one zoomed included, once", () => {
    const group = chartGroup();
    const a = fakeChart(group);
    const b = fakeChart(group);
    a.link.zoomed(R);
    group.resetZoom();
    expect(a.calls).toEqual([["all"]]);
    expect(b.calls).toEqual([["range", R], ["all"]]);
    expect(a.link.range()).toBeNull();
  });

  test("isZoomed follows the zoom per x axis kind, and subscribers hear when it is set or reset", () => {
    const group = chartGroup();
    const a = fakeChart(group);
    let changes = 0;
    const unsubscribe = group.subscribe(() => changes++);
    expect(group.isZoomed("step")).toBe(false);
    a.link.zoomed(R);
    expect(group.isZoomed("step")).toBe(true);
    expect(group.isZoomed("time")).toBe(false);
    a.link.zoomed({ min: 12, max: 15 }); // still zoomed: no change to hear
    group.resetZoom();
    expect(group.isZoomed("step")).toBe(false);
    expect(changes).toBe(2);
    unsubscribe();
    a.link.zoomed(R);
    expect(changes).toBe(2);
  });
});
