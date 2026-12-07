/** Waiting for the server to come back after "Restart server…". */

export interface RestartWait {
  startedAt: number; // `started_at` of the server that was asked to restart
  getStartedAt: () => Promise<number>; // asks the server now; rejects while it is down
  sleep: (ms: number) => Promise<void>;
  intervalMs?: number;
  timeoutMs?: number;
}

/** Asks until a server with another start time answers: true. False when none did in time
 * (the old one still answers, or nothing does). */
export async function waitForRestart({ startedAt, getStartedAt, sleep, intervalMs = 1000, timeoutMs = 60000 }: RestartWait) {
  for (let waited = 0; waited < timeoutMs; waited += intervalMs) {
    await sleep(intervalMs);
    try {
      if ((await getStartedAt()) !== startedAt) return true;
    } catch {
      // down while it restarts
    }
  }
  return false;
}
