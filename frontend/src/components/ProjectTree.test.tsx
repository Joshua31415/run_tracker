// @vitest-environment happy-dom
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, test, vi } from "vitest";
import type { ProjectGroup, Run } from "../api/types";
import { fakeApi } from "../test/fakeApi";
import { baseRoutes, runRow } from "../test/fixtures";
import { renderAt } from "../test/render";
import { ProjectTreeView } from "./ProjectTree";

const g = (id: number, name: string, parent: number | null, projects: string[] = []): ProjectGroup => ({ id, name, parent, projects });
const runs: Run[] = [
  runRow("grid/disc/1", "1"),
  runRow("grid/disc/2", "2"),
  runRow("grid/skills/a/3", "3"),
  runRow("grid/skills/b/4", "4"),
  runRow("local/loose/5", "5"),
].map((r) => ({ ...r, experiment: r.run_id.split("/").slice(1, -1).join("/") }));
const groups = [g(1, "push", null, ["disc"]), g(2, "skills", 1, ["skills/a", "skills/b"]), g(3, "empty", null)];

function show(options: {
  project?: string | null;
  projectGroup?: number | null;
  list?: ProjectGroup[];
  counted?: Run[];
  put?: (body: unknown) => unknown;
} = {}) {
  const { project = null, projectGroup = null, list = groups, counted = runs } = options;
  let stored = list;
  const onSelectProject = vi.fn();
  const api = fakeApi({
    ...baseRoutes(),
    "/settings": () => ({ ...(baseRoutes()["/settings"] as () => object)(), project_groups: stored }),
    "PUT /settings/project_groups": (r) => {
      stored = (r.body as { value: ProjectGroup[] }).value;
      return { project_groups: stored };
    },
  });
  renderAt("/", {
    "/": (
      <nav>
        <ProjectTreeView
          groups={list}
          runs={counted}
          allRuns={runs}
          project={project}
          projectGroup={projectGroup}
          noProject={false}
          onSelectProject={onSelectProject}
          feedback={{ report: (e) => { throw e; }, clear: () => {} }}
        />
      </nav>
    ),
  });
  const puts = () => api.requests.filter((r) => r.method === "PUT").map((r) => (r.body as { value: ProjectGroup[] }).value);
  return { onSelectProject, puts };
}

const item = (label: string) => screen.queryByText(label, { selector: ".label" })?.closest<HTMLElement>(".sidebar-row") ?? null;
const labels = () => [...document.querySelectorAll(".sidebar-row .label")].map((l) => l.textContent);
const count = (label: string) => item(label)?.querySelector(".count")?.textContent;

beforeEach(() => localStorage.clear());

describe("ProjectTreeView", () => {
  test("groups nest, count the runs of their projects, and come before the projects in no group", () => {
    show();
    expect(labels()).toEqual(["All projects", "empty", "push", "skills", "skills/a", "skills/b", "disc", "loose"]);
    expect(count("All projects")).toBe("5");
    expect(count("push")).toBe("4");
    expect(count("skills")).toBe("2");
    expect(count("empty")).toBe("0");
    expect(item("skills/a")?.style.paddingLeft).toBe("24px");
  });

  test("a click on a project selects it; a click on a group's name selects it and opens or closes it", async () => {
    const { onSelectProject } = show();
    await userEvent.click(within(item("disc") as HTMLElement).getByText("disc"));
    expect(onSelectProject).toHaveBeenLastCalledWith("disc");
    await userEvent.click(within(item("skills") as HTMLElement).getByText("skills"));
    expect(onSelectProject).toHaveBeenLastCalledWith(null, 2);
    expect(item("skills/a")).toBeNull();
    expect(localStorage.getItem("tracker.collapsedProjectGroups")).toBe("[2]");
  });

  test("▸/▾ opens or closes a group without selecting it", async () => {
    const { onSelectProject } = show();
    await userEvent.click(screen.getByRole("button", { name: "Collapse skills" }));
    expect(item("skills/a")).toBeNull();
    expect(onSelectProject).not.toHaveBeenCalled();
  });

  test("the selected group is active; All projects is not", () => {
    show({ projectGroup: 1 });
    expect(item("push")?.classList.contains("active")).toBe(true);
    expect(item("All projects")?.classList.contains("active")).toBe(false);
  });

  test("the groups around the selected project stay open", () => {
    localStorage.setItem("tracker.collapsedProjectGroups", "[1,2]");
    show({ project: "skills/a" });
    expect(item("skills/a")).not.toBeNull();
    expect(item("push")?.querySelector(".tree-toggle")?.hasAttribute("disabled")).toBe(true);
  });

  test("the groups around the selected group stay open; the group itself can close", () => {
    localStorage.setItem("tracker.collapsedProjectGroups", "[1,2]");
    show({ projectGroup: 2 });
    expect(item("skills")).not.toBeNull();
    expect(item("skills/a")).toBeNull();
    expect(item("push")?.querySelector(".tree-toggle")?.hasAttribute("disabled")).toBe(true);
    expect(item("skills")?.querySelector(".tree-toggle")?.hasAttribute("disabled")).toBe(false);
  });

  test("within the search, the selected group stays listed", () => {
    show({ projectGroup: 2, counted: runs.filter((r) => r.experiment === "loose") });
    expect(labels()).toEqual(["All projects", "empty", "push", "skills", "loose"]);
  });

  test("within the search, a group without a project left is not listed; an empty group is", () => {
    show({ counted: runs.filter((r) => r.experiment === "loose") });
    expect(labels()).toEqual(["All projects", "empty", "loose"]);
  });

  test("+ makes a group at the top level", async () => {
    const { puts } = show();
    const heading = screen.getByRole("heading", { name: "Projects" }).parentElement as HTMLElement;
    await userEvent.click(within(heading).getByRole("button", { name: "+" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Name" }), "new");
    await userEvent.click(screen.getByRole("button", { name: "Create" }));
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()[0].at(-1)).toEqual(g(4, "new", null));
  });

  test("a project's ⋯ moves it into a group", async () => {
    const { puts } = show();
    await userEvent.click(within(item("loose") as HTMLElement).getByRole("button", { name: "⋯" }));
    const panel = document.querySelector(".popover-panel") as HTMLElement;
    expect(within(panel).getByRole("button", { name: "Top level" }).hasAttribute("disabled")).toBe(true);
    await userEvent.click(within(panel).getByRole("button", { name: "skills" }));
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()[0][1].projects).toEqual(["skills/a", "skills/b", "loose"]);
  });

  test("deleting a group asks first and moves its contents up", async () => {
    const { puts } = show();
    const confirm = vi.fn(() => true);
    Object.defineProperty(window, "confirm", { value: confirm, configurable: true, writable: true });
    await userEvent.click(within(item("skills") as HTMLElement).getByRole("button", { name: "⋯" }));
    await userEvent.click(screen.getByRole("button", { name: "Delete…" }));
    expect(confirm).toHaveBeenCalled();
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()[0]).toEqual([g(1, "push", null, ["disc", "skills/a", "skills/b"]), g(3, "empty", null)]);
  });

  test("deleting the selected group selects its parent", async () => {
    const { onSelectProject } = show({ projectGroup: 2 });
    Object.defineProperty(window, "confirm", { value: () => true, configurable: true, writable: true });
    await userEvent.click(within(item("skills") as HTMLElement).getByRole("button", { name: "⋯" }));
    await userEvent.click(screen.getByRole("button", { name: "Delete…" }));
    await waitFor(() => expect(onSelectProject).toHaveBeenCalledWith(null, 1));
  });

  describe("drag and drop", () => {
    const TYPE = "application/x-tracker-project";
    const data = () => ({ setData() {}, types: [TYPE], effectAllowed: "", dropEffect: "" });
    const dragOver = (el: Element) => {
      fireEvent.dragEnter(el, { dataTransfer: data() });
      return !fireEvent.dragOver(el, { dataTransfer: data() });
    };

    test("a project dropped on a group goes into it; only places it can go take it", async () => {
      const { puts } = show();
      fireEvent.dragStart(item("loose") as HTMLElement, { dataTransfer: data() });
      expect(screen.getByText("Drop here for the top level")).not.toBeNull();
      expect(dragOver(screen.getByRole("heading", { name: "Projects" }))).toBe(false); // at the top already
      expect(dragOver(item("empty") as HTMLElement)).toBe(true);
      expect(item("empty")?.classList.contains("drop-target")).toBe(true);
      fireEvent.drop(item("empty") as HTMLElement, { dataTransfer: data() });
      await waitFor(() => expect(puts()).toHaveLength(1));
      expect(puts()[0][2]).toEqual(g(3, "empty", null, ["loose"]));
    });

    test("a group goes to the top level, never into itself or below", async () => {
      const { puts } = show();
      fireEvent.dragStart(item("push") as HTMLElement, { dataTransfer: data() });
      expect(dragOver(item("skills") as HTMLElement)).toBe(false);
      fireEvent.dragEnd(item("push") as HTMLElement, { dataTransfer: data() });
      fireEvent.dragStart(item("skills") as HTMLElement, { dataTransfer: data() });
      expect(dragOver(screen.getByText("Drop here for the top level"))).toBe(true);
      fireEvent.drop(screen.getByText("Drop here for the top level"), { dataTransfer: data() });
      await waitFor(() => expect(puts()).toHaveLength(1));
      expect(puts()[0][1].parent).toBeNull();
    });

    test("holding a project over a closed group opens it", () => {
      localStorage.setItem("tracker.collapsedProjectGroups", "[1]");
      vi.useFakeTimers();
      show();
      expect(item("skills")).toBeNull();
      fireEvent.dragStart(item("loose") as HTMLElement, { dataTransfer: data() });
      dragOver(item("push") as HTMLElement);
      act(() => vi.advanceTimersByTime(500));
      expect(item("skills")).not.toBeNull();
      vi.useRealTimers();
    });
  });
});
