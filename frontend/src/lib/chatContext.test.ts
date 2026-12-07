import { describe, expect, it } from "vitest";
import { chatContext, lookingAt, type ContextInput } from "./chatContext";

const input = (over: Partial<ContextInput>): ContextInput => ({
  pathname: "/",
  search: "",
  checkedRunIds: [],
  groupNames: new Map(),
  ...over,
});

describe("chatContext", () => {
  it("describes the runs table with project, sweeps and checked runs", () => {
    const i = input({ search: "?experiment=gait&sweep=a&sweep=b", checkedRunIds: ["r1", "r2"] });
    expect(chatContext(i)).toBe("Page: runs table\nProject: gait\nSweeps selected: a, b\nRuns checked: r1, r2");
    expect(lookingAt(i)).toBe("gait › a, b · 2 runs checked");
  });

  it("names all projects", () => {
    expect(chatContext(input({ search: "?all=1" }))).toBe("Page: runs table\nProject: all projects");
  });

  it("resolves group IDs through the group names", () => {
    const i = input({ search: "?experiment=gait&group=3&group=4", groupNames: new Map([[3, "Good"]]) });
    expect(chatContext(i)).toBe("Page: runs table\nProject: gait\nGroups selected: Good, 4");
  });

  it("says when no sweep is selected", () => {
    expect(chatContext(input({ search: "?experiment=gait&nosweep=1" }))).toBe(
      "Page: runs table\nProject: gait\nNo sweep selected",
    );
  });

  it("describes the run page", () => {
    expect(chatContext(input({ pathname: "/run", search: "?id=x", checkedRunIds: ["r1"] }))).toBe("Page: run\nOpen run: x");
  });

  it("describes the compare page", () => {
    expect(chatContext(input({ pathname: "/compare", search: "?ids=a&ids=b" }))).toBe(
      "Page: compare\nCompared runs: a, b",
    );
  });

  it("describes the notes, cluster and deleted pages", () => {
    expect(chatContext(input({ pathname: "/notes", search: "?experiment=gait" }))).toBe("Page: notes\nProject: gait");
    expect(chatContext(input({ pathname: "/cluster" }))).toBe("Page: cluster queue");
    expect(chatContext(input({ pathname: "/deleted" }))).toBe("Page: deleted runs");
  });

  it("gives short looking-at lines", () => {
    expect(lookingAt(input({ pathname: "/run", search: "?id=x" }))).toBe("run x");
    expect(lookingAt(input({ pathname: "/cluster" }))).toBe("cluster queue");
    expect(lookingAt(input({ search: "?experiment=gait&sweep=a&sweep=b", checkedRunIds: ["r1"] }))).toBe(
      "gait › a, b · 1 run checked",
    );
  });
});
