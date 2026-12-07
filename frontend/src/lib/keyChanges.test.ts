import { describe, expect, test } from "vitest";
import { MISSING } from "../api/types";
import { parseValue, renameChoices, swapRename, valueText, withDefault, withRename } from "./keyChanges";

// The rows of a new run against the most common values of older runs, after a rename of
// `algo.mode_classifier` to `algo.mode_reward_model` (and `algo.classifier_lr` to `algo.mode_reward_model_lr`).
const rows = [
  { key: "algo.classifier_lr", baseline: 3e-4, value: MISSING },
  { key: "algo.mode_classifier.activation", baseline: "elu", value: MISSING },
  { key: "algo.mode_reward_model.activation", baseline: MISSING, value: "elu" },
  { key: "algo.mode_reward_model.input_mask_probability", baseline: MISSING, value: 0 },
  { key: "algo.mode_reward_model_lr", baseline: MISSING, value: 3e-4 },
  { key: "env.flatten", baseline: true, value: false },
];

describe("renameChoices", () => {
  test("pairs a key only the run has with keys only the reference has whose ending matches", () => {
    expect(renameChoices(rows[4], rows, true)).toEqual([
      { old: "algo.classifier_lr", new: "algo.mode_reward_model_lr" },
    ]);
  });

  test("every key only the other side has when no ending matches, best match first", () => {
    const other = [
      { key: "a.x_rate", baseline: 1, value: MISSING },
      { key: "a.zz", baseline: 1, value: MISSING },
      { key: "a.new_one", baseline: MISSING, value: 1 },
    ];
    expect(renameChoices(other[2], other, true).map((r) => r.old)).toEqual(["a.x_rate", "a.zz"]);
  });

  test("offers the whole section when the last key part is the same", () => {
    expect(renameChoices(rows[2], rows, true)).toEqual([
      { old: "algo.mode_classifier.activation", new: "algo.mode_reward_model.activation" },
      { old: "algo.mode_classifier.*", new: "algo.mode_reward_model.*" },
    ]);
  });

  test("from the reference's side, and with the run's names as the old ones", () => {
    expect(renameChoices(rows[1], rows, false)[0]).toEqual({
      old: "algo.mode_reward_model.activation",
      new: "algo.mode_classifier.activation",
    });
    expect(renameChoices(rows[1], rows, true)[0]).toEqual({
      old: "algo.mode_classifier.activation",
      new: "algo.mode_reward_model.activation",
    });
  });

  test("none for a row both sides have, or without a partner", () => {
    expect(renameChoices(rows[5], rows, true)).toEqual([]);
    expect(renameChoices(rows[4], [rows[4], rows[5]], true)).toEqual([]);
  });
});

describe("editing the lists", () => {
  test("a rename of the same old key is replaced", () => {
    expect(
      withRename(
        [
          { old: "a", new: "b" },
          { old: "c", new: "d" },
        ],
        { old: "a", new: "x" },
      ),
    ).toEqual([
      { old: "c", new: "d" },
      { old: "a", new: "x" },
    ]);
  });

  test("turning a rename around drops another rename of its new key", () => {
    expect(
      swapRename(
        [
          { old: "a", new: "b" },
          { old: "b", new: "z" },
          { old: "c", new: "d" },
        ],
        "a",
      ),
    ).toEqual([
      { old: "b", new: "a" },
      { old: "c", new: "d" },
    ]);
    expect(swapRename([{ old: "a.*", new: "b.*" }], "nope")).toEqual([{ old: "a.*", new: "b.*" }]);
  });

  test("a default of the same key is replaced", () => {
    expect(withDefault([{ key: "a", value: 1 }], { key: "a", value: 2 })).toEqual([{ key: "a", value: 2 }]);
  });
});

describe("values", () => {
  test("typed text is JSON, else text", () => {
    expect(parseValue(" 0 ")).toBe(0);
    expect(parseValue("[256, 256]")).toEqual([256, 256]);
    expect(parseValue("true")).toBe(true);
    expect(parseValue("pkg.mod:Class")).toBe("pkg.mod:Class");
    expect(parseValue('"0"')).toBe("0");
  });

  test("valueText reads back as the same value", () => {
    for (const value of [0, 0.01, "elu", "0", "true", " x", [256, 256], null, false, { a: 1 }]) {
      expect(parseValue(valueText(value))).toEqual(value);
    }
    expect(valueText("elu")).toBe("elu");
    expect(valueText("0")).toBe('"0"');
  });
});
