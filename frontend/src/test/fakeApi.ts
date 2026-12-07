/** For component tests: `fetch` replaced by a fake server that answers each API path from a table
 * of routes. A route returns the JSON body, throws `HttpError` for an error answer, or throws any
 * other error to make the request itself fail (as when the server cannot be reached). */

import { vi } from "vitest";

export class HttpError extends Error {
  readonly status: number;

  constructor(status: number, detail: string) {
    super(detail);
    this.status = status;
  }
}

export interface Request {
  method: string;
  path: string; // without "/api"
  params: URLSearchParams;
  body: unknown; // parsed JSON, or undefined
}

/** Keyed "GET /run", "PUT /settings/pinned_curves", ...; a bare path means GET. */
export type Routes = Record<string, (request: Request) => unknown>;

const json = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json" } });

/** Installs the fake (undone by `vi.unstubAllGlobals`). `routes` can be changed afterwards; every
 * request is recorded in `requests`. A path without a route answers 404. */
export function fakeApi(routes: Routes) {
  const requests: Request[] = [];
  vi.stubGlobal("fetch", async (input: string, init: RequestInit = {}) => {
    const url = new URL(input, "http://localhost");
    const method = init.method ?? "GET";
    const request: Request = {
      method,
      path: url.pathname.replace(/^\/api/, ""),
      params: url.searchParams,
      body: typeof init.body === "string" ? JSON.parse(init.body) : undefined,
    };
    requests.push(request);
    const route = routes[`${method} ${request.path}`] ?? (method === "GET" ? routes[request.path] : undefined);
    if (route === undefined) return json({ detail: `no route for ${method} ${request.path}` }, 404);
    try {
      const value = await route(request);
      return value === undefined ? new Response(null, { status: 204 }) : json(value);
    } catch (e) {
      if (e instanceof HttpError) return json({ detail: e.message }, e.status);
      throw e;
    }
  });
  return { routes, requests };
}

/** A route that makes the request fail as when the server cannot be reached. */
export const offline = () => {
  throw new TypeError("Failed to fetch");
};
