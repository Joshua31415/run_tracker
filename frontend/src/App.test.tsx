// @vitest-environment happy-dom
import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { act } from "react";
import { describe, expect, test } from "vitest";
import { queryKeys } from "./api/hooks";
import { App } from "./App";
import { rememberRunsView } from "./lib/lastRunsView";
import { fakeApi, type Routes } from "./test/fakeApi";
import { bareServerInfo, baseRoutes, describeStatus, runDetail, serverInfo } from "./test/fixtures";
import { testQueryClient } from "./test/render";

function showAt(url: string, routes: Routes = {}) {
  const api = fakeApi({ ...baseRoutes(), ...routes });
  const client = testQueryClient();
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[url]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { ...api, client };
}

describe("App header", () => {
  test("away from the table, the title and the back link return to the table as it was last shown", async () => {
    rememberRunsView("?tag=x&sort=started%3Aasc");
    showAt("/deleted");
    expect(screen.getByRole("link", { name: "Experiments" }).getAttribute("href")).toBe("/?tag=x&sort=started%3Aasc");
    expect((await screen.findByRole("link", { name: "← Runs" })).getAttribute("href")).toBe("/?tag=x&sort=started%3Aasc");
    expect(document.title).toBe("Deleted runs · Experiments");
  });

  test("on the table, the title link shows all runs", () => {
    rememberRunsView("?tag=x");
    showAt("/?tag=x");
    expect(screen.getByRole("link", { name: "Experiments" }).getAttribute("href")).toBe("/");
  });

  test('"Restart server" is not in the header but in the "Server status" panel', async () => {
    showAt("/deleted");
    // The server info has loaded (the page shows the days it keeps files), so a restart button
    // in the header would be shown by now.
    expect(await screen.findByText(/for 7 days/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Restart server/ })).toBeNull();
    expect(screen.getByRole("button", { name: "Server status" })).toBeTruthy();
  });
});

describe("App header: render", () => {
  const renderStatus = () => ({ enabled: true, running: false, progress: null });

  test("the current install shows the render element", async () => {
    showAt("/deleted", { "/render/status": renderStatus });
    expect(await screen.findByText("No render running")).toBeTruthy();
  });

  test("an install that renders nothing has none", async () => {
    const { requests } = showAt("/deleted", {
      "/server/info": () => bareServerInfo(),
      "/render/status": () => ({ enabled: false, running: false, progress: null }),
    });
    expect(await screen.findByText(/for 7 days/)).toBeTruthy(); // the server info has loaded
    expect(requests.some((r) => r.path === "/render/status")).toBe(false);
    expect(screen.queryByText("Rendering off")).toBeNull();
    expect(document.querySelector(".render-progress")).toBeNull();
  });
});

describe("App header: cluster", () => {
  test("header link to the cluster page", async () => {
    showAt("/deleted", {
      "/server/info": () => serverInfo({ cluster_sources: ["grid"] }),
    });
    const link = await screen.findByRole("link", { name: "grid" });
    expect(link.getAttribute("href")).toBe("/cluster");
  });

  test("no header link without cluster sources", async () => {
    showAt("/deleted", { "/server/info": () => serverInfo({ cluster_sources: [] }) });
    expect(await screen.findByText(/for 7 days/)).toBeTruthy(); // the server info has loaded
    expect(screen.queryByRole("link", { name: "grid" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Clusters" })).toBeNull();
  });
});

describe("App: descriptions", () => {
  test("the run page shows a new description once describing has ended", async () => {
    const id = "grid/exp/run-1";
    const { routes, client } = showAt(`/run?id=${encodeURIComponent(id)}`, {
      "/run": () => ({ ...runDetail(id, "first run"), description: "Old line" }),
      "/describe/status": () => describeStatus({ finished_at: 100 }),
    });
    await screen.findByText("Old line");
    await waitFor(() => expect(client.getQueryData(queryKeys.describeStatus)).toBeDefined());

    routes["/run"] = () => ({ ...runDetail(id, "first run"), description: "New line" });
    act(() => client.setQueryData(queryKeys.describeStatus, describeStatus({ finished_at: 200 })));

    expect(await screen.findByText("New line")).toBeTruthy();
  });
});
