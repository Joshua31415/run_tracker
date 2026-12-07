import { describe, expect, test } from "vitest";
import { waitForRestart } from "./restart";

const sleep = async () => {};

describe("waitForRestart", () => {
  test("true once a server with another start time answers", async () => {
    const answers: (number | Error)[] = [100, new Error("down"), new Error("down"), 250];
    let asked = 0;
    const getStartedAt = async () => {
      const answer = answers[asked++];
      if (answer instanceof Error) throw answer;
      return answer;
    };
    expect(await waitForRestart({ startedAt: 100, getStartedAt, sleep })).toBe(true);
    expect(asked).toBe(4);
  });

  test("false when the old server keeps answering, or none does", async () => {
    const old = async () => 100;
    expect(await waitForRestart({ startedAt: 100, getStartedAt: old, sleep, intervalMs: 1000, timeoutMs: 3000 })).toBe(false);
    const down = async (): Promise<number> => {
      throw new Error("down");
    };
    expect(await waitForRestart({ startedAt: 100, getStartedAt: down, sleep, intervalMs: 1000, timeoutMs: 3000 })).toBe(false);
  });
});
