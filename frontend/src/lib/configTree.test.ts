import { describe, expect, test } from "vitest";
import { buildConfigTree, filterConfig, formatConfigValue, onlyKeys, splitConfigKey, type ConfigNode } from "./configTree";

describe("splitConfigKey", () => {
  test("splits on dots", () => {
    expect(splitConfigKey("agent.algorithm.warmup_iterations")).toEqual(["agent", "algorithm", "warmup_iterations"]);
  });

  test("a YAML key that is a joint-name regex stays one part", () => {
    // as in the real configs: the YAML key `.*_hip_pitch_joint` under `joint_pos`
    expect(splitConfigKey("env.scene.robot.init_state.joint_pos..*_hip_pitch_joint")).toEqual([
      "env",
      "scene",
      "robot",
      "init_state",
      "joint_pos",
      ".*_hip_pitch_joint",
    ]);
    expect(splitConfigKey("init_state.joint_vel..*")).toEqual(["init_state", "joint_vel", ".*"]);
    expect(splitConfigKey("stiffness..*_shoulder_.*")).toEqual(["stiffness", ".*_shoulder_.*"]);
    expect(splitConfigKey(".*_knee_joint")).toEqual([".*_knee_joint"]);
  });

  test("leading, trailing and doubled dots never give an empty part", () => {
    expect(splitConfigKey(".a.b")).toEqual([".a", "b"]);
    expect(splitConfigKey("a.b.")).toEqual(["a", "b."]);
    expect(splitConfigKey("a..b")).toEqual(["a", ".b"]);
    expect(splitConfigKey("a...b")).toEqual(["a", "..b"]);
    expect(splitConfigKey(".a.")).toEqual([".a."]);
    expect(splitConfigKey("...")).toEqual(["..."]);
  });

  test("an empty key is one part with a visible name", () => {
    expect(splitConfigKey("")).toEqual(['""']);
  });
});

/** The tree as nested [name, value-or-children] pairs, for readable expectations. */
function shape(nodes: ConfigNode[]): unknown[] {
  return nodes.map((n) => {
    if (n.children.length === 0) return [n.name, n.value];
    return n.hasValue ? [n.name, n.value, shape(n.children)] : [n.name, shape(n.children)];
  });
}

describe("buildConfigTree", () => {
  test("nests keys by their parts, in config order", () => {
    const tree = buildConfigTree({ "agent.seed": 1, "agent.algorithm.gamma": 0.99, "env.dt": 0.005, "agent.x": [1, 2] });
    expect(shape(tree)).toEqual([
      ["agent", [["seed", 1], ["algorithm", [["gamma", 0.99]]], ["x", [1, 2]]]],
      ["env", [["dt", 0.005]]],
    ]);
  });

  test("regex keys are leaves next to their siblings", () => {
    const tree = buildConfigTree({
      "joint_pos..*_hip_pitch_joint": -0.1,
      "joint_pos..*_knee_joint": 0.3,
      "joint_vel..*": 0,
    });
    expect(shape(tree)).toEqual([
      ["joint_pos", [[".*_hip_pitch_joint", -0.1], [".*_knee_joint", 0.3]]],
      ["joint_vel", [[".*", 0]]],
    ]);
  });

  test("odd keys give no empty names and do not throw", () => {
    const tree = buildConfigTree({ ".a.b": 1, "a.b.": 2, "a..b": 3, "...": 4, "": 5 });
    const names: string[] = [];
    const walk = (nodes: ConfigNode[]) => nodes.forEach((n) => (names.push(n.name), walk(n.children)));
    walk(tree);
    expect(names).not.toContain("");
    expect(shape(tree)).toEqual([
      [".a", [["b", 1]]],
      ["a", [["b.", 2], [".b", 3]]],
      ["...", 4],
      ['""', 5],
    ]);
  });

  test("a key that is both a value and a parent keeps both", () => {
    const tree = buildConfigTree({ "a.b": {}, "a.b.c": 1 });
    expect(shape(tree)).toEqual([["a", [["b", {}, [["c", 1]]]]]]);
  });

  test("leaves carry the full key", () => {
    const [agent] = buildConfigTree({ "agent.seed": 1 });
    expect(agent.children[0].key).toBe("agent.seed");
  });
});

describe("formatConfigValue", () => {
  test("exact, unlike table cells: strings as they are, everything else as JSON", () => {
    expect(formatConfigValue("mode_curriculum")).toBe("mode_curriculum");
    expect(formatConfigValue(0.000123456)).toBe("0.000123456");
    expect(formatConfigValue(null)).toBe("null");
    expect(formatConfigValue(false)).toBe("false");
    expect(formatConfigValue({})).toBe("{}");
    expect(formatConfigValue([0, 0, -9.81])).toBe("[0,0,-9.81]");
  });
});

describe("filterConfig", () => {
  const config = {
    "agent.algorithm.warmup_iterations": 500,
    "agent.run_name": "gait-k8-nowarmup",
    "env.sim.dt": 0.005,
    "env.sim.gravity": [0, 0, -9.81],
  };

  test("an empty query keeps everything", () => {
    expect(filterConfig(config, " ")).toEqual(config);
  });

  test("matches the key or the shown value, ignoring case", () => {
    expect(Object.keys(filterConfig(config, "WARMUP"))).toEqual(["agent.algorithm.warmup_iterations", "agent.run_name"]);
    expect(Object.keys(filterConfig(config, "-9.81"))).toEqual(["env.sim.gravity"]);
    expect(Object.keys(filterConfig(config, "0.005"))).toEqual(["env.sim.dt"]);
    expect(Object.keys(filterConfig({ "a.b": null, "a.c": 1 }, "null"))).toEqual(["a.b"]);
  });
});

describe("onlyKeys", () => {
  test("keeps the entries whose key is listed, in config order; listed keys the config lacks are skipped", () => {
    const config = { "a.x": 1, "a.y": 2, "b.z": 3 };
    expect(onlyKeys(config, ["b.z", "a.x", "gone"])).toEqual({ "a.x": 1, "b.z": 3 });
    expect(Object.keys(onlyKeys(config, ["b.z", "a.x"]))).toEqual(["a.x", "b.z"]);
    expect(onlyKeys(config, [])).toEqual({});
  });
});
