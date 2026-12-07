import { afterEach, describe, expect, test, vi } from "vitest";
import { ApiError, buildQuery, createGroup, errorText, fileSweep, isAccessLinkNeeded, isNoteConflict, moveGroup, moveItems, renameSweep, setNote, setRunSweep, startSync, subscribeAccessLinkNeeded } from "./client";

describe("buildQuery", () => {
  test("repeats arrays, encodes values and leaves out undefined", () => {
    expect(buildQuery({ ids: ["a/b", "c"], max_points: 10, x: undefined })).toBe("ids=a%2Fb&ids=c&max_points=10");
  });

  test("an empty array adds nothing", () => {
    expect(buildQuery({ columns: [] })).toBe("");
  });
});

describe("startSync", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  const respond = (status: number, body: unknown) =>
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(body), { status })));

  test("202 is started", async () => {
    respond(202, { started: true });
    await expect(startSync()).resolves.toBe("started");
  });

  test("409 is busy", async () => {
    respond(409, { detail: "a job is running" });
    await expect(startSync()).resolves.toBe("busy");
  });

  test("500 throws an ApiError with the server's detail", async () => {
    respond(500, { detail: "boom" });
    const error = await startSync().catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 500, detail: "boom" });
  });
});

describe("access link", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  const respond = (status: number, detail: string) =>
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail }), { status })));

  test("a 401 from any route marks that the dashboard needs its access link, and tells the listeners", async () => {
    respond(500, "boom");
    await startSync().catch(() => undefined);
    expect(isAccessLinkNeeded()).toBe(false);
    const listener = vi.fn();
    const unsubscribe = subscribeAccessLinkNeeded(listener);
    respond(401, "token required");
    const error = await startSync().catch((e: unknown) => e);
    expect(error).toMatchObject({ status: 401, detail: "token required" });
    expect(isAccessLinkNeeded()).toBe(true);
    expect(listener).toHaveBeenCalledTimes(1);
    unsubscribe();
  });
});

describe("setNote", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  const annotations = { favorite: false, hidden: false, note: "n", baseline_run_id: null, tags: [] };

  test("asks the browser to finish the request after the page is gone, when keepalive is set", async () => {
    const fetch = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify(annotations)));
    vi.stubGlobal("fetch", fetch);
    await setNote("e/x/1", "n", "", { keepalive: true });
    expect(fetch.mock.calls[0][1]).toMatchObject({ method: "PUT", keepalive: true });
    await setNote("e/x/1", "n", "");
    expect(fetch.mock.calls[1][1]?.keepalive).toBeUndefined();
  });

  test("sends the note the text is based on, and a refused save is a note conflict", async () => {
    const fetch = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify(annotations)));
    vi.stubGlobal("fetch", fetch);
    await setNote("e/x/1", "new", "old");
    expect(JSON.parse(String(fetch.mock.calls[0][1]?.body))).toEqual({ id: "e/x/1", text: "new", base: "old" });
    expect(isNoteConflict(new ApiError(409, "The note was changed somewhere else."))).toBe(true);
    expect(isNoteConflict(new ApiError(500, "boom"))).toBe(false);
    expect(isNoteConflict(new TypeError("Failed to fetch"))).toBe(false);
  });
});

describe("errorText", () => {
  test("an ApiError shows the server's detail", () => {
    expect(errorText(new ApiError(409, "tag 'x' already exists"))).toBe("tag 'x' already exists");
  });

  test("another error shows its message", () => {
    expect(errorText(new TypeError("Failed to fetch"))).toBe("Failed to fetch");
  });
});

describe("groups and sweeps", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  /** Runs `call` against a fake server; returns the request it made. */
  async function sent(call: () => Promise<unknown>, answer: unknown = {}, status = 200) {
    const fetch = vi.fn(async (_url: string, _init?: RequestInit) =>
      status === 204 ? new Response(null, { status }) : new Response(JSON.stringify(answer), { status }),
    );
    vi.stubGlobal("fetch", fetch);
    await call();
    const [url, init] = fetch.mock.calls[0];
    return { url, method: init?.method, body: init?.body === undefined ? undefined : JSON.parse(String(init.body)) };
  }

  test("moveGroup sends a null parent as null", async () => {
    expect(await sent(() => moveGroup(4, null))).toEqual({ url: "/api/groups/4", method: "PATCH", body: { parent_id: null } });
  });

  test("moveItems sends the groups, sweeps and a null parent as null", async () => {
    const r = await sent(() => moveItems([1], ["s"], null), undefined, 204);
    expect(r).toEqual({ url: "/api/tree/move", method: "POST", body: { groups: [1], sweeps: ["s"], parent_id: null } });
  });

  test("createGroup sends its parent", async () => {
    const r = await sent(() => createGroup("a", "d", 2));
    expect(r).toEqual({ url: "/api/groups", method: "POST", body: { name: "a", description: "d", parent_id: 2 } });
  });

  test("fileSweep sends a null group as null", async () => {
    expect((await sent(() => fileSweep("s", null))).body).toEqual({ name: "s", group_id: null });
  });

  test("renameSweep", async () => {
    const r = await sent(() => renameSweep("a", "b"), []);
    expect(r).toEqual({ url: "/api/sweeps/rename", method: "POST", body: { old: "a", new: "b" } });
  });

  test("setRunSweep", async () => {
    const r = await sent(() => setRunSweep(["a"], "s"), null, 204);
    expect(r).toEqual({ url: "/api/runs/sweep", method: "POST", body: { ids: ["a"], sweep: "s" } });
  });
});
