import { describe, expect, test } from "vitest";
import { lastRunsView } from "./lastRunsView";
import type { StorageLike } from "./sessionValue";

/** An in-memory `sessionStorage`: one per browser tab. */
function tabStorage(): StorageLike {
  const data = new Map<string, string>();
  return {
    getItem: (k) => data.get(k) ?? null,
    setItem: (k, v) => void data.set(k, v),
    removeItem: (k) => void data.delete(k),
  };
}

describe("lastRunsView", () => {
  test("the table's last URL in this tab", () => {
    const storage = tabStorage();
    const view = lastRunsView(() => storage);
    view.remember("?tag=x&sort=started:asc");
    expect(view.runsHomeUrl()).toBe("/?tag=x&sort=started:asc");
    // A reload of the tab reads it back.
    expect(lastRunsView(() => storage).runsHomeUrl()).toBe("/?tag=x&sort=started:asc");
  });

  test("the project is part of it", () => {
    const view = lastRunsView(tabStorage);
    view.remember("?experiment=a&tag=t&status=failed");
    expect(view.runsHomeUrl()).toBe("/?experiment=a&tag=t&status=failed");
  });

  test("in a fresh tab, and after the table was at /, it is /", () => {
    const view = lastRunsView(tabStorage);
    expect(view.runsHomeUrl()).toBe("/");
    view.remember("?q=k8");
    view.remember("");
    expect(view.runsHomeUrl()).toBe("/");
  });
});
