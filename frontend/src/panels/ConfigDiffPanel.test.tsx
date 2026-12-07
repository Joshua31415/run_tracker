// @vitest-environment happy-dom
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import { MISSING, type RunDiff, type Settings } from "../api/types";
import { formatStarted } from "../lib/format";
import { fakeApi } from "../test/fakeApi";
import { baseRoutes, runDetail, runRow, settings } from "../test/fixtures";
import { renderAt } from "../test/render";
import { ConfigDiffPanel } from "./ConfigDiffPanel";

const ID = "grid/exp/run-1";
const BASELINE = "grid/exp/run-0";
const feedback = { report: () => {}, clear: () => {} };

function show(diff: RunDiff, description: string | null = null) {
  fakeApi({
    ...baseRoutes(),
    "/run/diff": () => diff,
    "/runs": () => ({ runs: [runRow(ID, "run 1"), runRow(BASELINE, "run 0")] }),
  });
  const run = { ...runDetail(ID, "run 1"), description };
  renderAt("/", { "/": <ConfigDiffPanel run={run} feedback={feedback} /> });
}

const rows = [
  { key: "agent.lr", baseline: 0.001, value: 0.003 },
  { key: "env.seed", baseline: 1, value: 2 },
];

describe("ConfigDiffPanel", () => {
  test("without a baseline: the keys that differ from the most common values of the experiment", async () => {
    show({ baseline: null, reference: "common", reference_runs: 16, folds: [], sections: [], rows });
    expect(await screen.findByText("Differs from the most common values of the 16 runs in this project")).toBeTruthy();
    expect(screen.getAllByRole("columnheader").map((th) => th.textContent)).toEqual(["Key", "Most common", "This run"]);
    expect(screen.getByTitle("agent.lr").textContent).toBe("agent.lr");
    expect(screen.getByTitle("env.seed").textContent).toBe("env.seed");
  });

  test("Claude's line about the run comes first, above the differences", async () => {
    show({ baseline: null, reference: "common", reference_runs: 16, folds: [], sections: [], rows }, "k = 8 (k × λ grid)");
    const line = await screen.findByText("k = 8 (k × λ grid)", { exact: false });
    expect(line.textContent).toBe("k = 8 (k × λ grid) · by Claude");
    const source = await screen.findByText(/^Differs from/);
    expect(line.compareDocumentPosition(source) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  test("without a baseline and no differences: the run has the common values", async () => {
    show({ baseline: null, reference: "common", reference_runs: 16, folds: [], sections: [], rows: [] });
    expect(await screen.findByText("Same as the most common values of the 16 runs in this project.")).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
  });

  test("numbers in a row get enough digits to tell them apart", async () => {
    show({ baseline: null, reference: "common", reference_runs: 16, folds: [], sections: [], rows: [{ key: "agent.gamma", baseline: 0.99975, value: 0.99979 }] });
    expect(await screen.findByRole("cell", { name: "0.99975" })).toBeTruthy();
    expect(screen.getByRole("cell", { name: "0.99979" })).toBeTruthy();
  });

  test("alone in its project: asks for a baseline", async () => {
    show({ baseline: null, reference: null, reference_runs: 1, folds: [], sections: [], rows: [] });
    expect(await screen.findByText("This is the only run in its project. Pick a baseline to compare it with.")).toBeTruthy();
  });

  test("with a baseline run: the differences from that run", async () => {
    show({ baseline: BASELINE, reference: "run", reference_runs: 1, folds: [], sections: [], rows });
    expect((await screen.findByRole("link", { name: "run 0" })).closest(".diff-source")?.textContent).toBe(
      "Differences from run 0 (the project baseline)",
    );
    expect(screen.getAllByRole("columnheader").map((th) => th.textContent)).toEqual(["Key", "Baseline", "This run"]);
  });

  test("with a baseline run and no differences: says so", async () => {
    show({ baseline: BASELINE, reference: "run", reference_runs: 1, folds: [], sections: [], rows: [] });
    expect(await screen.findByText("No differences from the baseline.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "run 0" })).toBeTruthy();
  });

  test("runs of the same name are told apart in the heading and the baseline picker", async () => {
    const GRID = "grid/exp/gait-base-k1";
    const LOCAL = "local/exp/gait-base-k1";
    fakeApi({
      ...baseRoutes(),
      "/run/diff": () => ({ baseline: LOCAL, reference: "run", reference_runs: 1, folds: [], sections: [], rows }),
      "/runs": () => ({ runs: [runRow(ID, "run 1"), runRow(GRID, "gait-base-k1"), runRow(LOCAL, "gait-base-k1")] }),
    });
    renderAt("/", { "/": <ConfigDiffPanel run={runDetail(ID, "run 1")} feedback={feedback} /> });
    expect(await screen.findByRole("link", { name: "gait-base-k1 (local)" })).toBeTruthy();

    await userEvent.click(screen.getByRole("button", { name: "Baseline ▾" }));
    const items = [...document.querySelectorAll(".menu-list .menu-item")].map((b) => b.textContent);
    expect(items).toEqual([expect.stringMatching(/^gait-base-k1 \(grid\) Nov 18 /), expect.stringMatching(/^✓ gait-base-k1 \(local\) Nov 18 /)]);
  });

  test("in the baseline picker, a label that ends with the start time is not followed by it again", async () => {
    const EARLY = "grid/exp/2026-11-18_23-14-00_k8";
    const LATE = "grid/exp/2026-11-18_23-50-00_k8";
    const at = (id: string, started: string) => ({ ...runRow(id, "k8"), started });
    fakeApi({
      ...baseRoutes(),
      "/run/diff": () => ({ baseline: null, reference: "common", reference_runs: 3, folds: [], sections: [], rows }),
      "/runs": () => ({ runs: [runRow(ID, "run 1"), at(EARLY, "2026-11-18T23:14:00"), at(LATE, "2026-11-18T23:50:00")] }),
    });
    renderAt("/", { "/": <ConfigDiffPanel run={runDetail(ID, "run 1")} feedback={feedback} /> });
    await userEvent.click(await screen.findByRole("button", { name: "Baseline ▾" }));
    const items = [...document.querySelectorAll(".menu-list .menu-item")].map((b) => b.textContent);
    expect(items).toEqual([`k8 (${formatStarted("2026-11-18T23:50:00")})`, `k8 (${formatStarted("2026-11-18T23:14:00")})`]);
  });

  test("rows sharing a prefix are listed under it with their last key parts", async () => {
    show({
      baseline: null,
      reference: "common",
      reference_runs: 16,
      folds: [],
      sections: [],
      rows: [
        { key: "agent.algorithm.lr", baseline: 1, value: 2 },
        { key: "agent.algorithm.oc.ratio", baseline: null, value: 0.9 },
        { key: "agent.algorithm.oc.decay", baseline: MISSING, value: 0.9 },
      ],
    });
    await screen.findByTitle("agent.algorithm.lr");
    const keys = [...document.querySelectorAll("tbody .diff-tree-key")].map((td) => td.textContent);
    expect(keys).toEqual(["▾agent.algorithm", "lr", "▾oc", "decay", "ratio"]);
    // A heading closes and opens what is under it.
    await userEvent.click(screen.getByRole("button", { name: "agent.algorithm.oc" }));
    const closed = [...document.querySelectorAll("tbody .diff-tree-key")].map((td) => td.textContent);
    expect(closed).toEqual(["▾agent.algorithm", "lr", "▸oc2 keys"]);
    await userEvent.click(screen.getByRole("button", { name: "agent.algorithm" }));
    expect([...document.querySelectorAll("tbody .diff-tree-key")].map((td) => td.textContent)).toEqual(["▸agent.algorithm3 keys"]);
  });

  test("a section one side uses is a closed heading saying Not used and Used", async () => {
    show({
      baseline: null,
      reference: "common",
      reference_runs: 16,
      folds: [],
      sections: [{ key: "agent.algorithm.oc", baseline: false, value: true }],
      rows: [
        { key: "agent.algorithm.oc.decay", baseline: MISSING, value: 0.9 },
        { key: "agent.algorithm.oc.ratio", baseline: null, value: 0.9 },
      ],
    });
    const heading = (await screen.findByTitle("agent.algorithm.oc")).closest("tr")!;
    expect([...heading.querySelectorAll("td")].map((td) => td.textContent)).toEqual(["▸agent.algorithm.oc2 keys", "Not used", "Used", ""]);
    expect(screen.queryByTitle("agent.algorithm.oc.ratio")).toBeNull();
    await userEvent.click(within(heading).getByRole("button", { name: "agent.algorithm.oc" }));
    expect(screen.getByTitle("agent.algorithm.oc.ratio").textContent).toBe("ratio");
  });

  test("a section only one side has is one row; it opens to the keys inside", async () => {
    show({
      baseline: null,
      reference: "common",
      reference_runs: 16,
      folds: [{ key: "obs.mode", baseline: ["keypoint_pos"], value: ["joint_pos", "joint_vel"] }],
      sections: [],
      rows: [
        { key: "lr", baseline: 1, value: 2 },
        { key: "obs.mode.joint_pos", baseline: null, value: MISSING, subtree: "obs.mode.joint_pos" },
        { key: "obs.mode.joint_pos.clip", baseline: MISSING, value: 1, subtree: "obs.mode.joint_pos" },
        { key: "obs.mode.joint_vel.clip", baseline: MISSING, value: 1, subtree: "obs.mode.joint_vel" },
        { key: "obs.mode.keypoint_pos.clip", baseline: 1, value: MISSING, subtree: "obs.mode.keypoint_pos" },
      ],
    });
    const fold = (await screen.findByTitle("obs.mode")).closest("tr")!;
    expect([...fold.querySelectorAll("td")].slice(1, 3).map((td) => td.textContent)).toEqual(["keypoint_pos", "joint_pos, joint_vel"]);
    expect(screen.queryByTitle("obs.mode.joint_pos.clip")).toBeNull();
    expect(fold.querySelector(".diff-tree-key")?.textContent).toBe("▸obs.mode4 keys");
    await userEvent.click(within(fold).getByRole("button", { name: "obs.mode" }));
    const keys = [...document.querySelectorAll("tbody .diff-tree-key")].map((td) => td.textContent);
    expect(keys).toEqual(["lr", "▾obs.mode", "joint_pos", "clip", "joint_vel.clip", "keypoint_pos.clip"]);
  });

  test("paths that name the same file in another place are in a closed part at the end", async () => {
    show({
      baseline: null,
      reference: "common",
      reference_runs: 16,
      folds: [],
      sections: [],
      rows: [
        { key: "ckpt", baseline: "/cluster/models/v1/last.pt", value: "/home/models/v1/last.pt", moved: true },
        { key: "lr", baseline: 1, value: 2 },
      ],
    });
    const toggle = await screen.findByRole("button", { name: "Same file at another path (1)" });
    expect(screen.queryByTitle("ckpt")).toBeNull();
    await userEvent.click(toggle);
    expect(screen.getByTitle("ckpt").closest("tr")?.textContent).toBe("ckpt/cluster/models/v1/last.pt/home/models/v1/last.pt");
  });

  describe("renamed and added keys", () => {
    // A new run against older runs, after `algo.classifier` was renamed and `algo.rm.mask` added.
    const oneSided = [
      { key: "algo.classifier.dims", baseline: [8], value: MISSING },
      { key: "algo.rm.dims", baseline: MISSING, value: [8] },
      { key: "algo.rm.mask", baseline: MISSING, value: 0 },
      { key: "env.flatten", baseline: true, value: false },
    ];

    function showOneSided(initial: Partial<Settings> = {}) {
      let saved: Settings = { ...settings, ...initial };
      const api = fakeApi({
        ...baseRoutes(),
        "/settings": () => saved,
        "PUT /settings/config_key_renames": (r) => (saved = { ...saved, config_key_renames: (r.body as { value: Settings["config_key_renames"] }).value }),
        "PUT /settings/config_key_defaults": (r) => (saved = { ...saved, config_key_defaults: (r.body as { value: Settings["config_key_defaults"] }).value }),
        "/run/diff": () => ({ baseline: null, reference: "common", reference_runs: 16, folds: [], sections: [], rows: oneSided }),
        "/runs": () => ({ runs: [runRow(ID, "run 1")] }),
      });
      renderAt("/", { "/": <ConfigDiffPanel run={runDetail(ID, "run 1")} feedback={feedback} /> });
      return api;
    }

    // A key cell shows the key's last parts under its prefix's row; its tooltip is the whole key.
    const rowOf = async (key: string) => (await screen.findByTitle(key)).closest("tr")!;

    test("a row whose key only one side has offers a rename to a key only the other side has", async () => {
      const api = showOneSided();
      const row = await rowOf("algo.rm.dims");
      await userEvent.click(within(row).getByRole("button", { name: "Renamed…" }));
      const choices = [...document.querySelectorAll(".key-change-choice")].map((b) => b.textContent);
      expect(choices).toEqual(["algo.classifier.dims → algo.rm.dims", "algo.classifier.* → algo.rm.* (whole section)"]);
      await userEvent.click(screen.getByRole("button", { name: "algo.classifier.* → algo.rm.* (whole section)" }));
      const put = api.requests.find((r) => r.method === "PUT");
      expect(put?.body).toEqual({ value: [{ old: "algo.classifier.*", new: "algo.rm.*" }] });
    });

    test("Default… sets the value of runs without the key, prefilled with the known value", async () => {
      const api = showOneSided();
      const row = await rowOf("algo.rm.mask");
      expect(within(row).queryByRole("button", { name: "Renamed…" })).toBeTruthy();
      await userEvent.click(within(row).getByRole("button", { name: "Default…" }));
      const input = screen.getByRole("textbox", { name: "Value of algo.rm.mask in runs without it" }) as HTMLInputElement;
      expect(input.value).toBe("0");
      await userEvent.click(screen.getByRole("button", { name: "Set" }));
      const put = api.requests.find((r) => r.method === "PUT");
      expect(put?.path).toBe("/settings/config_key_defaults");
      expect(put?.body).toEqual({ value: [{ key: "algo.rm.mask", value: 0 }] });
    });

    test("a row both sides have gets no actions", async () => {
      showOneSided();
      const row = await rowOf("env.flatten");
      expect(within(row).queryByRole("button")).toBeNull();
    });

    test("Renamed keys lists, turns around and adds renames", async () => {
      const api = showOneSided({ config_key_renames: [{ old: "a.*", new: "b.*" }] });
      await userEvent.click(await screen.findByRole("button", { name: "Renamed keys ▾" }));
      expect(document.querySelector(".key-changes li")?.textContent).toContain("a.* → b.*");
      await userEvent.click(screen.getByRole("button", { name: "Turn around a.* → b.*" }));
      expect(api.requests.find((r) => r.method === "PUT")?.body).toEqual({ value: [{ old: "b.*", new: "a.*" }] });
    });

    test("the lab's record shows read-only under the settings' own entries, with its problems", async () => {
      const api = showOneSided({ config_key_renames: [{ old: "a", new: "b" }] });
      api.routes["/key-changes/lab"] = () => ({
        file: "/lab/changes.yaml",
        renames: [{ old: "algo.classifier.*", new: "algo.rm.*" }],
        defaults: [{ key: "algo.rm.mask", value: 0 }],
        files: ["/lab/changes.yaml", "/wt/changes.yaml"],
        problems: ["/wt/changes.yaml: bad"],
      });
      await userEvent.click(await screen.findByRole("button", { name: "Renamed keys ▾" }));
      const items = [...document.querySelectorAll(".key-changes li")].map((li) => li.textContent);
      expect(items).toEqual(["a → b⇄×", "algo.classifier.* → algo.rm.*"]);
      expect(screen.getByText("From the lab code").title).toBe("/lab/changes.yaml\n/wt/changes.yaml");
      expect(screen.getByText("/wt/changes.yaml: bad")).toBeTruthy();
      expect(screen.queryByRole("button", { name: /algo\.classifier/ })).toBeNull();
    });

    test("without a record in config.toml, no lab section", async () => {
      showOneSided();
      await userEvent.click(await screen.findByRole("button", { name: "Added keys ▾" }));
      expect(screen.queryByText("From the lab code")).toBeNull();
    });

    test("Added keys adds a typed value as JSON, else as text", async () => {
      const api = showOneSided();
      await userEvent.click(await screen.findByRole("button", { name: "Added keys ▾" }));
      await userEvent.type(screen.getByRole("textbox", { name: "Added key" }), "algo.rm.class_name");
      await userEvent.type(screen.getByRole("textbox", { name: "Value" }), "pkg:Cls");
      await userEvent.click(screen.getByRole("button", { name: "Add" }));
      expect(api.requests.find((r) => r.method === "PUT")?.body).toEqual({
        value: [{ key: "algo.rm.class_name", value: "pkg:Cls" }],
      });
    });
  });
});
