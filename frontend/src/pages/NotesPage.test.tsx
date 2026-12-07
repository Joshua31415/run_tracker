// @vitest-environment happy-dom
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import type { ExperimentNote } from "../api/types";
import { fakeApi, HttpError, type Request } from "../test/fakeApi";
import { baseRoutes, runRow } from "../test/fixtures";
import { renderAt } from "../test/render";
import { NotesPage } from "./NotesPage";

/** A fake server holding project notes in `notes`; a PUT with a base other than the stored note
 * (or the text) answers 409, as the real one does. */
function show(url: string, notes: Record<string, string> = {}) {
  const note = (experiment: string): ExperimentNote =>
    notes[experiment] ? { experiment, text: notes[experiment], updated_at: 1_700_000_000 } : { experiment, text: "", updated_at: null };
  const api = fakeApi({
    ...baseRoutes(),
    "/runs": () => ({ runs: [runRow("grid/g1_push/a", "a"), runRow("grid/a0_walk/b", "b")] }),
    "/experiment/notes": () =>
      Object.keys(notes)
        .filter((e) => notes[e])
        .map((experiment) => ({ experiment, updated_at: 1_700_000_000 })),
    "/experiment/note": (r: Request) => note(r.params.get("experiment")!),
    "PUT /experiment/note": (r: Request) => {
      const { experiment, text, base } = r.body as { experiment: string; text: string; base: string };
      const current = notes[experiment] ?? "";
      if (current !== base && current !== text) throw new HttpError(409, "The note was changed somewhere else.");
      notes[experiment] = text;
      return note(experiment);
    },
  });
  renderAt(url, { "/notes": <NotesPage />, "/run": <p>run page</p>, "/": <p>runs page</p> });
  return { api, notes };
}

const sidebar = () => within(screen.getByRole("navigation"));

describe("NotesPage", () => {
  test("lists every project, marks the ones with notes, and asks to pick one", async () => {
    show("/notes", { gone_project: "old findings" });
    expect(await sidebar().findByText("g1_push")).toBeTruthy();
    expect(await sidebar().findByText("gone_project")).toBeTruthy(); // a note outlives its runs
    expect(sidebar().getByText("a0_walk")).toBeTruthy();
    expect(sidebar().getByText("gone_project").closest("a")!.textContent).toContain("✎");
    expect(sidebar().getByText("g1_push").closest("a")!.textContent).not.toContain("✎");
    expect(screen.getByText(/Pick a project on the left/)).toBeTruthy();
  });

  test("a project with a note opens rendered; Edit shows the text", async () => {
    show("/notes?experiment=g1_push", { g1_push: "# Findings\n\n- k=8 works" });
    expect(await screen.findByRole("heading", { name: "Findings" })).toBeTruthy();
    expect(screen.getByText("k=8 works")).toBeTruthy();
    expect(screen.queryByRole("textbox", { name: "Note" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Edit" }));
    expect((screen.getByRole("textbox", { name: "Note" }) as HTMLTextAreaElement).value).toBe("# Findings\n\n- k=8 works");
  });

  test("a project without a note opens the editor; typing saves the note", async () => {
    const { api, notes } = show("/notes?experiment=a0_walk");
    const box = await screen.findByRole("textbox", { name: "Note" });
    await userEvent.type(box, "idea");
    await userEvent.tab(); // leaving the editor saves at once
    await waitFor(() => expect(notes.a0_walk).toBe("idea"));
    const puts = api.requests.filter((r) => r.method === "PUT");
    expect(puts.at(-1)!.body).toEqual({ experiment: "a0_walk", text: "idea", base: "" });
    expect(await screen.findByText("Saved")).toBeTruthy();
    expect(await sidebar().findByText("✎")).toBeTruthy(); // the list of notes is refetched
  });

  test("a note changed elsewhere is not overwritten", async () => {
    const { notes } = show("/notes?experiment=conflict_project", { conflict_project: "theirs" });
    await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
    notes.conflict_project = "changed in another tab";
    await userEvent.type(screen.getByRole("textbox", { name: "Note" }), " mine");
    await userEvent.tab();
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(notes.conflict_project).toBe("changed in another tab");
  });

  test("renders inline and block math; a formula with an error still leaves the rest", async () => {
    const text = "Reward $r = \\lambda k$ and \\$0.13.\n\n$$\n\\sum_i w_i\n$$\n\nBad: $\\frac{1$";
    show("/notes?experiment=math_project", { math_project: text });
    await screen.findByText(/Reward/);
    const page = document.body;
    expect(page.querySelectorAll(".katex").length).toBe(2); // inline and block
    expect(page.querySelectorAll(".katex-display").length).toBe(1);
    expect(screen.getByText(/Reward/).textContent).toContain("$0.13"); // \$ is a dollar sign
    expect(page.querySelector(".katex-error")?.textContent).toContain("\\frac{1"); // shown as typed, in red
  });

  test("Split shows the text and the preview side by side, the preview following the typing", async () => {
    show("/notes?experiment=split_project", { split_project: "# Ideas" });
    await userEvent.click(await screen.findByRole("button", { name: "Split" }));
    const box = screen.getByRole("textbox", { name: "Note" });
    const preview = screen.getByLabelText("Preview");
    expect(await within(preview).findByRole("heading", { name: "Ideas" })).toBeTruthy();
    await userEvent.type(box, "\n\n$x^2$");
    await waitFor(() => expect(preview.querySelector(".katex")).toBeTruthy());
    expect(screen.getByRole("button", { name: "Split" }).getAttribute("aria-pressed")).toBe("true");
    await userEvent.click(screen.getByRole("button", { name: "Edit" })); // Split is no longer the last choice
    expect(screen.queryByLabelText("Preview")).toBeNull();
  });

  test("a note opens in Split again when Split was the last view chosen", async () => {
    show("/notes?experiment=split_again", { split_again: "text" });
    await userEvent.click(await screen.findByRole("button", { name: "Split" }));
    cleanup();
    show("/notes?experiment=split_again", { split_again: "text" });
    expect(await screen.findByLabelText("Preview")).toBeTruthy();
    expect(screen.getByRole("textbox", { name: "Note" })).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Preview" }));
  });

  test("a link to a run in the note opens it in the app", async () => {
    show("/notes?experiment=link_project", { link_project: "[the baseline](/run?id=grid%2Fg1_push%2Fa)" });
    await userEvent.click(await screen.findByRole("link", { name: "the baseline" }));
    expect(screen.getByTestId("location").textContent).toBe("/run?id=grid%2Fg1_push%2Fa");
  });
});
