// @vitest-environment happy-dom
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import { fakeApi, offline } from "../test/fakeApi";
import { serverInfo } from "../test/fixtures";
import { testQueryClient, withClient } from "../test/render";
import { RestartButton } from "./RestartButton";

describe("RestartButton", () => {
  test("shows a disabled button titled with the error when the server info fails to load", async () => {
    fakeApi({ "/server/info": offline });
    render(<RestartButton />, { wrapper: withClient(testQueryClient()) });
    const button = await screen.findByRole("button", { name: "Restart server…" });
    expect((button as HTMLButtonElement).disabled).toBe(true);
    expect(button.getAttribute("title")).toBe("Could not load the server info: Failed to fetch");
  });

  test.each([
    ["experiment-tracker.service", "On the desktop: systemctl --user status experiment-tracker"],
    ["lab-tracker.service", "On the desktop: systemctl --user status lab-tracker"],
  ])("when the server (%s) does not come back, the error names its status command", async (unit, title) => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    fakeApi({ "/server/info": () => serverInfo({ unit }), "POST /server/restart": () => ({ restarting: true }) });
    vi.stubGlobal("confirm", () => true);
    render(<RestartButton />, { wrapper: withClient(testQueryClient()) });
    fireEvent.click(await screen.findByRole("button", { name: "Restart server…" }));
    await vi.advanceTimersByTimeAsync(61_000); // the same server answers all the while
    const error = await screen.findByText("The server did not come back within a minute");
    expect(error.getAttribute("title")).toBe(title);
  });
});
