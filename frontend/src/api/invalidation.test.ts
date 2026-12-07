import { QueryClient } from "@tanstack/react-query";
import { describe, expect, test } from "vitest";
import { invalidate, invalidatedBy, INVALIDATIONS } from "./invalidation";
import mutationsSource from "./mutations.ts?raw";
import pollingSource from "./polling.ts?raw";
import { queryKeys } from "./queries";

const families = (name: Parameters<typeof invalidatedBy>[0]) => invalidatedBy(name).map((key) => key[0]);

describe("invalidatedBy", () => {
  test.each(["deleteRuns", "restoreRuns"] as const)("%s refetches everything that lists runs or depends on one", (name) => {
    expect(families(name)).toEqual(
      expect.arrayContaining([
        "runs",
        "run",
        "tags",
        "groups",
        "sweeps",
        "deleted-runs",
        "run-diff",
        "compare-diff",
        "experiment-baselines",
        "varying-keys",
      ]),
    );
  });

  test("an annotation change refetches the runs, run details, tags, groups and sweeps only", () => {
    expect(families("setFavorite").sort()).toEqual(["groups", "run", "runs", "sweeps", "tags"]);
  });

  test.each(["createGroup", "moveGroup", "moveItems", "fileSweep", "setRunSweep", "renameSweep"] as const)("%s is an annotation change", (name) => {
    expect(invalidatedBy(name)).toEqual(INVALIDATIONS.setFavorite);
  });

  test("a baseline change refetches the runs, run details, run diffs and experiment baselines only", () => {
    expect(families("setBaseline").sort()).toEqual(["experiment-baselines", "run", "run-diff", "runs"]);
  });

  test("the ignored diff keys refetch the settings, both diffs and the keys that vary", () => {
    expect(families("setDiffIgnoreKeys").sort()).toEqual(["compare-diff", "run-diff", "settings", "varying-keys"]);
  });

  test.each(["startPlayback", "stopPlayback"] as const)("%s refetches the play status and the play check", (name) => {
    expect(families(name).sort()).toEqual(["play-check", "play-status"]);
  });

  test("every family is one of the query keys", () => {
    const known = new Set(
      [
        queryKeys.runs([]),
        queryKeys.run(""),
        queryKeys.runConfig(""),
        queryKeys.jobLog(""),
        queryKeys.runCode(""),
        queryKeys.scalars([], []),
        queryKeys.keys,
        queryKeys.varyingKeys(),
        queryKeys.settings,
        queryKeys.tags,
        queryKeys.groups,
        queryKeys.sweeps,
        queryKeys.syncStatus,
        queryKeys.runDiff(""),
        queryKeys.compareDiff([]),
        queryKeys.experimentBaselines,
        queryKeys.deletedRuns,
        queryKeys.serverInfo,
        queryKeys.renderStatus,
        queryKeys.serverStatus,
        queryKeys.playStatus,
        queryKeys.playCheck(""),
        queryKeys.describeStatus,
        queryKeys.experimentDescription(""),
        queryKeys.experimentNote(""),
        queryKeys.experimentNotes,
        queryKeys.chats,
        queryKeys.chat(""),
      ].map((key) => key[0]),
    );
    for (const name of Object.keys(INVALIDATIONS) as (keyof typeof INVALIDATIONS)[]) {
      for (const family of families(name)) expect(known).toContain(family);
    }
  });

  test("every mutation name used in the code has an entry, and every entry is used", () => {
    // Each mutation hook names itself as the first argument of the helper that builds it.
    const used = [...mutationsSource.matchAll(/\buse\w+\(\s*"(\w+)"/g)].map((m) => m[1]);
    expect(used.length).toBeGreaterThan(0);
    for (const name of used) expect(Object.keys(INVALIDATIONS)).toContain(name);
    // Besides the mutations, the table holds what the polling invalidates.
    const polled = [...pollingSource.matchAll(/\binvalidate\(\w+, "(\w+)"\)/g)].map((m) => m[1]);
    expect(new Set([...used, ...polled])).toEqual(new Set(Object.keys(INVALIDATIONS)));
  });
});

describe("invalidate", () => {
  test("invalidates the families of the change, whatever the rest of their key", async () => {
    const client = new QueryClient();
    const keys = [
      queryKeys.runDiff("e/x/1"),
      queryKeys.runDiff("e/x/1", "e/x/2"),
      queryKeys.compareDiff(["e/x/1", "e/x/2"]),
      queryKeys.settings,
      queryKeys.run("e/x/1"),
      queryKeys.tags,
    ];
    for (const key of keys) client.setQueryData(key, {});
    await invalidate(client, "setDiffIgnoreKeys");
    const invalidated = keys.map((key) => client.getQueryState(key)?.isInvalidated);
    expect(invalidated).toEqual([true, true, true, true, false, false]);
  });
});
