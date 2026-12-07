import { describe, expect, test } from "vitest";
import { DEFAULT_SORT, followUrlSearch, parseTableView, withFilter, withProject, withTableView } from "./runsView";

const params = (s: string) => new URLSearchParams(s);

describe("parseTableView", () => {
  test("defaults: no search, hidden runs left out, newest first", () => {
    expect(parseTableView(params(""))).toEqual({ search: "", showHidden: false, viewed: "all", sorting: DEFAULT_SORT });
  });

  test("reads q, hidden=1 and sort", () => {
    expect(parseTableView(params("q=gait&hidden=1&sort=iteration%3Aasc"))).toEqual({
      search: "gait",
      showHidden: true,
      viewed: "all",
      sorting: [{ id: "iteration", desc: false }],
    });
  });

  test("reads viewed=no and viewed=yes; anything else is all", () => {
    expect(parseTableView(params("viewed=no")).viewed).toBe("unviewed");
    expect(parseTableView(params("viewed=yes")).viewed).toBe("viewed");
    expect(parseTableView(params("viewed=maybe")).viewed).toBe("all");
  });

  test("a column ID with colons is split at the last one", () => {
    const view = parseTableView(params("sort=config%3Aagent.x%3Adesc&sort=scalar%3ATrain%2Fr%3Aasc"));
    expect(view.sorting).toEqual([
      { id: "config:agent.x", desc: true },
      { id: "scalar:Train/r", desc: false },
    ]);
  });

  test("malformed sort entries are skipped; none left means the default", () => {
    expect(parseTableView(params("sort=iteration&sort=%3Aasc&sort=x%3Aup")).sorting).toEqual(DEFAULT_SORT);
    expect(parseTableView(params("sort=bad&sort=status%3Adesc")).sorting).toEqual([{ id: "status", desc: true }]);
  });
});

describe("withTableView", () => {
  test("writes the changed parts and keeps the filter", () => {
    const next = withTableView(params("tag=promising"), {
      search: "k8",
      showHidden: true,
      sorting: [{ id: "scalar:Train/r", desc: false }],
    });
    expect(next.get("tag")).toBe("promising");
    expect(parseTableView(next)).toEqual({
      search: "k8",
      showHidden: true,
      viewed: "all",
      sorting: [{ id: "scalar:Train/r", desc: false }],
    });
  });

  test("defaults are left out of the URL", () => {
    const next = withTableView(params("q=x&hidden=1&viewed=no&sort=status%3Aasc&experiment=e"), {
      search: "",
      showHidden: false,
      viewed: "all",
      sorting: DEFAULT_SORT,
    });
    expect(next.toString()).toBe("experiment=e");
  });

  test("leaves the parts not given alone and does not change its input", () => {
    const before = params("q=x&hidden=1");
    const next = withTableView(before, { search: "y" });
    expect(next.toString()).toBe("q=y&hidden=1");
    expect(before.toString()).toBe("q=x&hidden=1");
  });
});

test("the viewed filter is written as viewed=no|yes and kept when the sidebar filter changes", () => {
  expect(withTableView(params(""), { viewed: "unviewed" }).toString()).toBe("viewed=no");
  expect(withTableView(params(""), { viewed: "viewed" }).toString()).toBe("viewed=yes");
  expect(withFilter(params("viewed=no"), { kind: "favorites" }).get("viewed")).toBe("no");
});

describe("withFilter", () => {
  test("replaces the filter and keeps search, hidden and sort", () => {
    const next = withFilter(params("tag=a&q=x&hidden=1&sort=status%3Aasc"), { kind: "group", id: 3 });
    expect(next.toString()).toBe("group=3&q=x&hidden=1&sort=status%3Aasc");
  });

  test("keeps the status filter", () => {
    expect(withFilter(params("tag=a&status=failed&status=timeout"), { kind: "favorites" }).toString()).toBe(
      "favorites=1&status=failed&status=timeout",
    );
  });

  test("keeps All projects", () => {
    expect(withFilter(params("all=1&tag=x"), { kind: "favorites" }).toString()).toBe("favorites=1&all=1");
  });

  test("all runs drops the filter", () => {
    expect(withFilter(params("favorites=1&q=x"), { kind: "all" }).toString()).toBe("q=x");
  });

  test("keeps the project", () => {
    expect(withFilter(params("experiment=a&tag=x&q=k8"), { kind: "group", id: 3 }).toString()).toBe("experiment=a&group=3&q=k8");
    expect(withFilter(params("experiment=a&tag=x&status=failed"), { kind: "all" }).toString()).toBe("experiment=a&status=failed");
  });
});

describe("withProject", () => {
  test("another project keeps the view filter, statuses, search, hidden and sort", () => {
    const next = withProject(params("experiment=a&tag=t&status=failed&q=x&hidden=1&sort=status%3Aasc"), "b");
    expect(next.toString()).toBe("experiment=b&tag=t&status=failed&q=x&hidden=1&sort=status%3Aasc");
  });

  test("a project for a URL without one comes first", () => {
    expect(withProject(params("favorites=1&q=x"), "a").toString()).toBe("experiment=a&favorites=1&q=x");
  });

  test("all projects replaces the project with all=1, and does not change its input", () => {
    const before = params("experiment=a&group=3&status=failed");
    expect(withProject(before, null).toString()).toBe("all=1&group=3&status=failed");
    expect(before.toString()).toBe("experiment=a&group=3&status=failed");
    expect(withProject(params("all=1&q=x"), null).toString()).toBe("all=1&q=x");
  });

  test("a project replaces all=1", () => {
    expect(withProject(params("all=1&tag=t"), "a").toString()).toBe("experiment=a&tag=t");
  });

  test("a project group is pgroup=<id>; it replaces a project, and a project or all=1 replaces it", () => {
    expect(withProject(params("experiment=a&tag=t"), null, 4).toString()).toBe("pgroup=4&tag=t");
    expect(withProject(params("pgroup=4&tag=t"), "a").toString()).toBe("experiment=a&tag=t");
    expect(withProject(params("pgroup=4&tag=t"), null).toString()).toBe("all=1&tag=t");
  });

  test("another view filter keeps the project group", () => {
    expect(withFilter(params("pgroup=4&tag=t"), { kind: "favorites" }).toString()).toBe("favorites=1&pgroup=4");
  });
});

describe("followUrlSearch (the search box and the URL's q)", () => {
  test("the URL catching up with typed text is not adopted; older pending writes are dropped", () => {
    expect(followUrlSearch(["a", "ab", "abc"], "ab")).toEqual({ pending: ["abc"], adopt: false });
    expect(followUrlSearch(["abc"], "abc")).toEqual({ pending: [], adopt: false });
  });

  test("a q the box did not write (Back, Forward, a link) is adopted and clears the pending writes", () => {
    expect(followUrlSearch(["k8"], "")).toEqual({ pending: [], adopt: true });
    expect(followUrlSearch([], "older")).toEqual({ pending: [], adopt: true });
  });
});
