/** What the user is looking at, for the chat: a text sent with each message, and a short line for
 * the panel. Built from the page's URL (see `runFilters.ts`) and the runs checked in the table. */

import { useSyncExternalStore } from "react";
import { parseProject, parseProjectGroup } from "./runFilters";

export interface ContextInput {
  pathname: string;
  search: string;
  checkedRunIds: string[]; // only used on the runs table
  groupNames: Map<number, string>;
}

interface Page {
  name: string;
  project: string | null; // a name, a project group, "all projects", or none
  sweeps: string[];
  groups: string[];
  noSweep: boolean;
  checked: string[];
  openRun: string | null;
  compared: string[];
}

function describePage({ pathname, search, checkedRunIds, groupNames }: ContextInput): Page {
  const params = new URLSearchParams(search);
  const page: Page = {
    name: "",
    project: null,
    sweeps: [],
    groups: [],
    noSweep: false,
    checked: [],
    openRun: null,
    compared: [],
  };
  switch (pathname) {
    case "/": {
      page.name = "runs table";
      {
        const group = parseProjectGroup(params);
        page.project = parseProject(params)
          ?? (group !== null ? `the projects of project group ${group}` : params.get("all") === "1" ? "all projects" : null);
      }
      page.sweeps = params.getAll("sweep");
      page.groups = params
        .getAll("group")
        .filter((g) => /^\d+$/.test(g))
        .map((g) => groupNames.get(Number(g)) ?? g);
      page.noSweep = params.get("nosweep") === "1";
      page.checked = checkedRunIds;
      break;
    }
    case "/run":
      page.name = "run";
      page.openRun = params.get("id") || null;
      break;
    case "/compare":
      page.name = "compare";
      page.compared = params.getAll("ids");
      break;
    case "/notes":
      page.name = "notes";
      page.project = parseProject(params);
      break;
    case "/cluster":
      page.name = "cluster queue";
      break;
    case "/deleted":
      page.name = "deleted runs";
      break;
    default:
      page.name = pathname;
  }
  return page;
}

/** The lines sent with a message; only those that apply. */
export function chatContext(input: ContextInput): string {
  const p = describePage(input);
  const lines = [`Page: ${p.name}`];
  if (p.project !== null) lines.push(`Project: ${p.project}`);
  if (p.sweeps.length > 0) lines.push(`Sweeps selected: ${p.sweeps.join(", ")}`);
  if (p.groups.length > 0) lines.push(`Groups selected: ${p.groups.join(", ")}`);
  if (p.noSweep) lines.push("No sweep selected");
  if (p.checked.length > 0) lines.push(`Runs checked: ${p.checked.join(", ")}`);
  if (p.openRun !== null) lines.push(`Open run: ${p.openRun}`);
  if (p.compared.length > 0) lines.push(`Compared runs: ${p.compared.join(", ")}`);
  return lines.join("\n");
}

/** One short line for the panel, e.g. "gait › gait-kxl-grid · 3 runs checked". */
export function lookingAt(input: ContextInput): string {
  const p = describePage(input);
  const scope = [...p.sweeps, ...p.groups];
  if (p.noSweep) scope.push("no sweep");
  let line = p.name;
  if (p.openRun !== null) line = `run ${p.openRun}`;
  else if (p.compared.length > 0) line = `compare ${p.compared.length} runs`;
  else if (p.project !== null) line = scope.length > 0 ? `${p.project} › ${scope.join(", ")}` : p.project;
  else if (scope.length > 0) line = scope.join(", ");
  if (p.checked.length > 0) line += ` · ${p.checked.length} ${p.checked.length === 1 ? "run" : "runs"} checked`;
  return line;
}

// --- the runs checked in the table: set by the runs page, read by the chat ---

let checked: string[] = [];
const listeners = new Set<() => void>();

export function setCheckedRuns(ids: string[]): void {
  if (ids.length === checked.length && ids.every((id, i) => id === checked[i])) return;
  checked = ids;
  for (const listener of listeners) listener();
}

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
};

export function useCheckedRuns(): string[] {
  return useSyncExternalStore(subscribe, () => checked);
}
