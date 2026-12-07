import { describe, expect, test } from "vitest";
import { diffTree, parentPath, sectionList, type DiffNode } from "./diffTree";

const key = (k: string) => k;

/** Each node as "  " × depth + label (+ " *" when it has rows). */
function outline<T>(nodes: DiffNode<T>[], depth = 0): string[] {
  return nodes.flatMap((n) => [`${"  ".repeat(depth)}${n.label}${n.items.length > 0 ? " *" : ""}`, ...outline(n.children, depth + 1)]);
}

describe("diffTree", () => {
  test("a shared prefix is shown once; chains of single parts read as one label", () => {
    const keys = [
      "agent.algorithm.intrinsic_reward_weight",
      "agent.algorithm.mode_reward_model.target_mode_distance",
      "agent.algorithm.optimality_constraint.optimality_ratio",
      "agent.algorithm.optimality_constraint.task_value",
      "env.observations.mode_inference",
    ];
    expect(outline(diffTree(keys, key))).toEqual([
      "agent.algorithm",
      "  intrinsic_reward_weight *",
      "  mode_reward_model.target_mode_distance *",
      "  optimality_constraint",
      "    optimality_ratio *",
      "    task_value *",
      "env.observations.mode_inference *",
    ]);
  });

  test("a single row keeps its whole key; a node with a row and children keeps both", () => {
    expect(outline(diffTree(["agent.lr"], key))).toEqual(["agent.lr *"]);
    expect(outline(diffTree(["a.b", "a.b.c", "a.b.d"], key))).toEqual(["a.b *", "  c *", "  d *"]);
  });

  test("under a base, keys are relative to it; the top of the config is its own node", () => {
    const nodes = diffTree(["obs.joints", "obs.joints.clip", "obs.keys.scale"], key, "obs");
    expect(outline(nodes)).toEqual(["joints *", "  clip *", "keys.scale *"]);
    expect(nodes[0].path).toBe("obs.joints");
    expect(outline(diffTree(["", "a"], key))).toEqual(["(top level) *", "a *"]);
  });

  test("a path in keep is a node of its own", () => {
    expect(outline(diffTree(["a.oc.ratio", "b"], key, "", new Set(["a.oc"])))).toEqual(["a.oc", "  ratio *", "b *"]);
  });

  test("parentPath and sectionList", () => {
    expect(parentPath("a.b.c")).toBe("a.b");
    expect(parentPath("a")).toBe("");
    expect(sectionList(["joint_pos", "joint_vel"])).toBe("joint_pos, joint_vel");
    expect(sectionList([])).toBe("(none)");
  });
});
