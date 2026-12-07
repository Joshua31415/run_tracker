/** For component tests (`// @vitest-environment happy-dom`): renders inside a router, with a
 * query client that has the app's defaults. Before each test, importing this file installs a fake
 * `fetch` that answers only the server info (`serverInfo`: the current install), so that a
 * component that reads the install's capabilities asks no real server; a test's own `fakeApi`
 * replaces it. After each test, it unmounts what the test rendered, removes the fake `fetch` and
 * other stubs and mocks, and restores real timers. */

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, vi } from "vitest";
import { QUERY_DEFAULTS } from "../api/hooks";
import { fakeApi } from "./fakeApi";
import { serverInfo } from "./fixtures";

beforeEach(() => {
  fakeApi({ "/server/info": () => serverInfo() });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

/** The app's query defaults, but a failed query is not tried again. */
export function testQueryClient() {
  return new QueryClient({ defaultOptions: { queries: { ...QUERY_DEFAULTS, retry: false } } });
}

/** The current path and query, for tests that follow a navigation. */
// oxlint-disable-next-line react/only-export-components -- test helper, never hot-reloaded
function Location() {
  const location = useLocation();
  return <output data-testid="location">{location.pathname + location.search}</output>;
}

/** Renders `routes` (path → element) at `url`. */
export function renderAt(url: string, routes: Record<string, ReactNode>, client = testQueryClient()) {
  const result = render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[url]}>
        <Routes>
          {Object.entries(routes).map(([path, element]) => (
            <Route key={path} path={path} element={element} />
          ))}
        </Routes>
        <Location />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { ...result, client };
}

/** Wraps a hook or component in the query client. */
export function withClient(client: QueryClient) {
  return ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}
