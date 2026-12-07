// @vitest-environment happy-dom
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test, vi } from "vitest";
import { fakeApi } from "../test/fakeApi";
import { serverInfo } from "../test/fixtures";
import { testQueryClient, withClient } from "../test/render";
import { ServerStatusButton } from "./ServerStatus";

const status = () => ({ unit: "experiment-tracker.service", text: "active (running)" });

describe("ServerStatusButton", () => {
  test('the panel has "Restart server…" next to Refresh; it asks before restarting', async () => {
    const api = fakeApi({
      "/server/status": status,
      "/server/info": () => serverInfo(),
      "POST /server/restart": () => ({ restarting: true }),
    });
    const confirm = vi.fn(() => false);
    vi.stubGlobal("confirm", confirm);
    render(<ServerStatusButton />, { wrapper: withClient(testQueryClient()) });
    await userEvent.click(screen.getByRole("button", { name: "Server status" }));

    const head = (await screen.findByRole("button", { name: "Refresh" })).parentElement!;
    const restart = await within(head).findByRole("button", { name: "Restart server…" });
    await userEvent.click(restart);
    expect(confirm).toHaveBeenCalledOnce();
    expect(api.requests.some((r) => r.method === "POST")).toBe(false);
  });
});
