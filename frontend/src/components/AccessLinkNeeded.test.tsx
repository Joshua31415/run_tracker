// @vitest-environment happy-dom
import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, test } from "vitest";
import { App } from "../App";
import { HttpError, fakeApi } from "../test/fakeApi";
import { baseRoutes } from "../test/fixtures";
import { testQueryClient } from "../test/render";

describe("access link needed", () => {
  test("a 401 from the API replaces the whole dashboard with the one page that says what to do", async () => {
    const tokenRequired = () => {
      throw new HttpError(401, "token required");
    };
    fakeApi(Object.fromEntries(Object.keys(baseRoutes()).map((path) => [path, tokenRequired])));
    render(
      <QueryClientProvider client={testQueryClient()}>
        <MemoryRouter initialEntries={["/"]}>
          <App />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const message = await screen.findByText(/This dashboard needs its access link/);
    expect(message.textContent).toBe(
      "This dashboard needs its access link. Run tracker url on the machine that serves it and open the link it" +
        " prints.",
    );
    expect(screen.getByText("tracker url").tagName).toBe("CODE");
    expect(screen.queryByRole("link", { name: "Experiments" })).toBeNull(); // no header, no table
    expect(screen.queryByRole("textbox")).toBeNull(); // and no login form
  });
});
