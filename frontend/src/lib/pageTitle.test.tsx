// @vitest-environment happy-dom
import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, test } from "vitest";
import { pageTitle, usePageTitle } from "./pageTitle";

afterEach(cleanup);

describe("pageTitle", () => {
  test("the page's part, then the app's name; the runs table has the name only", () => {
    expect(pageTitle("gait-k8 (grid)")).toBe("gait-k8 (grid) · Experiments");
    expect(pageTitle("Compare (3)")).toBe("Compare (3) · Experiments");
    expect(pageTitle("Deleted runs")).toBe("Deleted runs · Experiments");
    expect(pageTitle("")).toBe("Experiments");
  });
});

describe("usePageTitle", () => {
  function Page({ title }: { title: string }) {
    usePageTitle(title);
    return null;
  }

  test("sets the document title while the page is shown", () => {
    const { rerender, unmount } = render(<Page title="Deleted runs" />);
    expect(document.title).toBe("Deleted runs · Experiments");
    rerender(<Page title="Compare (2)" />);
    expect(document.title).toBe("Compare (2) · Experiments");
    unmount();
    expect(document.title).toBe("Experiments");
  });
});
