import { describe, expect, test } from "vitest";
import {
  deleteBlockedReason,
  deleteConfirmText,
  localDeleteWarning,
  purgeConfirmText,
  purgeSelectedConfirmText,
  selectionForContextMenu,
  sourceOfRun,
  sourcesText,
} from "./runActions";

describe("selectionForContextMenu", () => {
  test("a right-click on a selected run keeps the selection", () => {
    expect(selectionForContextMenu(["a", "b"], "b")).toEqual(["a", "b"]);
  });

  test("a right-click on another run selects only that run", () => {
    expect(selectionForContextMenu(["a", "b"], "c")).toEqual(["c"]);
    expect(selectionForContextMenu([], "c")).toEqual(["c"]);
  });
});

describe("deleteBlockedReason", () => {
  test("null when no run is still training here, or there are none", () => {
    expect(deleteBlockedReason([{ deletable: true }, { deletable: true }])).toBeNull();
    expect(deleteBlockedReason([])).toBeNull();
  });

  test("names how many runs are still training here", () => {
    expect(deleteBlockedReason([{ deletable: false }])).toBe(
      "This run is still training on this computer. Stop the training before deleting.",
    );
    expect(deleteBlockedReason([{ deletable: false }, { deletable: false }])).toMatch(/^These runs are/);
    expect(deleteBlockedReason([{ deletable: true }, { deletable: false }])).toMatch(/^1 run of these are/);
  });
});

describe("confirm texts", () => {
  test("one run is named, several are counted, and the ssh sources are named as untouched", () => {
    expect(deleteConfirmText(["k8"], 30, ["grid"])).toContain('Delete the run "k8"?');
    expect(deleteConfirmText(["a", "b", "c"], 30, ["grid"])).toContain("Delete 3 runs?");
    expect(deleteConfirmText(["a"], 30, [])).toContain("kept for 30 days");
    expect(deleteConfirmText(["a"], 1, [])).toContain("kept for 1 day ");
    expect(deleteConfirmText(["a"], undefined, [])).toContain("kept for a while");
    expect(deleteConfirmText(["a"], 30, ["grid"])).toMatch(/then removed\. Nothing is deleted on grid\.$/);
    expect(deleteConfirmText(["a", "b", "c"], 30, ["grid", "cl2", "grid"])).toContain("Nothing is deleted on grid and cl2.");
  });

  test("deleting only local runs names no other copy", () => {
    const text = deleteConfirmText(["a"], 30, []);
    expect(text).toMatch(/then removed\.$/);
    expect(text).not.toContain("cluster");
    expect(text).not.toContain("Nothing is deleted");
  });

  test("purging names the run; an ssh run comes back from its source; a local run's files are its only copy", () => {
    expect(purgeConfirmText("grid/exp/run")).toContain("grid/exp/run");
    expect(purgeConfirmText("grid/exp/run")).toContain('"Restore" would copy it again from grid at the next sync');
    expect(purgeConfirmText("local/exp/run", true)).toContain("only copy. It cannot be restored afterwards.");
    expect(purgeConfirmText("local/exp/run", true)).not.toContain("copy it again");
  });

  test("purging selected runs counts them and names their ssh sources", () => {
    expect(purgeSelectedConfirmText(3, 0, ["grid"])).toBe(
      "Remove the files of 3 deleted runs from this computer now? This cannot be undone. Nothing is deleted on grid.",
    );
    expect(purgeSelectedConfirmText(1, 0, ["grid"])).toMatch(/^Remove the files of 1 deleted run from this computer now\? /);
    expect(purgeSelectedConfirmText(3, 1, ["grid"])).toContain(
      "cannot be undone. 1 run of them was trained on this computer: its files are the only copy and cannot be restored afterwards.",
    );
    expect(purgeSelectedConfirmText(2, 2, [])).toBe(
      "Remove the files of 2 deleted runs from this computer now? This cannot be undone. They were trained on this computer: " +
        "their files are the only copy and cannot be restored afterwards.",
    );
  });

  test("sourceOfRun is the first part of a run ID", () => {
    expect(sourceOfRun("grid/main/exp/run")).toBe("grid");
  });
});

describe("localDeleteWarning", () => {
  test("null without local runs", () => {
    expect(localDeleteWarning([], 3, 30)).toBeNull();
  });

  test("one local run: names it, says where it goes and when it is gone for good", () => {
    const text = localDeleteWarning(["k8"], 1, 30)!;
    expect(text).toMatch(/^⚠ The run "k8" was trained on this computer\. Its folder in the training logs is the only copy\./);
    expect(text).not.toContain("cluster");
    expect(text).toContain('Deleting moves it to ".tracker-trash"');
    expect(text).toContain("After 30 days it is removed for good and cannot be brought back");
    expect(text).toMatch(/Delete anyway\?$/);
  });

  test("some of the runs: counts and lists them, five at most", () => {
    expect(localDeleteWarning(["a", "b"], 3, 1)).toMatch(/^⚠ 2 runs of these \("a", "b"\) were trained/);
    expect(localDeleteWarning(["a", "b"], 2, 1)).toMatch(/^⚠ These 2 runs were trained on this computer\. Their folders .* are the only copy/);
    expect(localDeleteWarning(["a", "b", "c", "d", "e", "f", "g"], 9, 1)).toContain('"e" and 2 more) were');
    expect(localDeleteWarning(["a"], 1, undefined)).toContain("After a while it is removed");
    expect(localDeleteWarning(["a"], 1, 0)).toContain("At the next sync it is removed");
  });
});

describe("sourcesText", () => {
  test("names one source, or lists several once each", () => {
    expect(sourcesText(["a"])).toBe("a");
    expect(sourcesText(["a", "b", "a"])).toBe("a and b");
    expect(sourcesText(["a", "b", "c"])).toBe("a, b and c");
  });
});
