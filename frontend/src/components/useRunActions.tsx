import type { ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import {
  useAssignTag,
  useDeleteRuns,
  useOpenFolder,
  useServerInfo,
  useSetHidden,
  useSetViewed,
  useUnassignTag,
} from "../api/hooks";
import type { Run, Tag } from "../api/types";
import { useCapabilities } from "../api/useCapabilities";
import { useSetRunSweep } from "../api/mutations";
import { withFeedback, type ActionFeedback } from "../lib/feedback";
import { deleteBlockedReason, deleteConfirmText, localDeleteWarning } from "../lib/runActions";
import { compareUrl } from "../lib/selection";
import { TagInput } from "./TagEditor";

/** One thing that can be done with the selected runs. The toolbar (`ActionButtons`) and the
 * right-click menu (`ActionMenu`) both show the list from `useRunActions`, so an action added
 * there appears in both, unless it is `menuOnly`. An action either runs at once (`run`) or first
 * asks for more in a panel (`panel`, e.g. which tag). */
export interface RunAction {
  key: string;
  label: string;
  title?: string;
  disabled: boolean;
  style?: "primary" | "danger";
  run?: () => void;
  panel?: (close: () => void) => ReactNode;
  menuOnly?: boolean; // only in the right-click menu, not in the toolbar
}

interface Options {
  selectedRuns: Run[]; // the runs acted on, in the order they were selected
  labels: ReadonlyMap<string, string>; // run ID → a name that tells it apart (see `runLabels`)
  tags: Tag[];
  sweepNames: string[]; // every distinct sweep of all runs, sorted, for the suggestions of Set sweep…
  feedback: ActionFeedback;
  onDeleted: (ids: string[]) => void;
}

/** Tag, Remove tag, Set sweep… and Clear sweep (for runs without a sweep from their job), Hide/Unhide, Mark as
 * viewed/not viewed (menu only), Show in folder (menu only, one run, only when the server has a desktop), Delete… and
 * Compare for the selected runs. Hide turns into Unhide when every selected run is hidden; Mark as viewed into Mark as
 * not viewed when every selected run is viewed. */
export function useRunActions({ selectedRuns, labels, tags, sweepNames, feedback, onDeleted }: Options): RunAction[] {
  const navigate = useNavigate();
  const assign = useAssignTag();
  const unassign = useUnassignTag();
  const setSweep = useSetRunSweep();
  const setHidden = useSetHidden();
  const setViewed = useSetViewed();
  const deleteRuns = useDeleteRuns();
  const openFolder = useOpenFolder();
  const serverInfo = useServerInfo();
  const { desktop } = useCapabilities().features;

  const ids = selectedRuns.map((r) => r.run_id);
  const none = ids.length === 0;
  const tagsOnAll = tags.map((t) => t.name).filter((name) => selectedRuns.every((r) => r.annotations.tags.includes(name)));
  const tagsOnAny = [...new Set(selectedRuns.flatMap((r) => r.annotations.tags))].sort();
  const hasJobSweep = selectedRuns.some((r) => r.sweep !== null && !r.sweep_by_hand);
  const allByHand = !none && selectedRuns.every((r) => r.sweep_by_hand);
  const allHidden = !none && selectedRuns.every((r) => r.annotations.hidden);
  const allViewed = !none && selectedRuns.every((r) => r.annotations.viewed);
  const deleteBlocked = deleteBlockedReason(selectedRuns);

  const confirmDelete = () => {
    const nameOf = (r: Run) => labels.get(r.run_id) ?? r.display_name;
    const keepDays = serverInfo.data?.trash_keep_days;
    const local = selectedRuns.filter((r) => r.local);
    const sshSources = selectedRuns.filter((r) => !r.local).map((r) => r.source);
    if (!window.confirm(deleteConfirmText(selectedRuns.map(nameOf), keepDays, sshSources))) return;
    const warning = localDeleteWarning(local.map(nameOf), selectedRuns.length, keepDays);
    if (warning !== null && !window.confirm(warning)) return;
    withFeedback(deleteRuns.mutateAsync(ids), feedback, () => onDeleted(ids));
  };

  const actions: RunAction[] = [
    {
      key: "tag",
      label: "Tag",
      title: "Add a tag to the selected runs",
      disabled: none,
      panel: () => (
        <TagInput names={tags.map((t) => t.name)} exclude={tagsOnAll} onSubmit={(tag) => withFeedback(assign.mutateAsync({ ids, tag }), feedback)} />
      ),
    },
    {
      key: "untag",
      label: "Remove tag",
      disabled: none || tagsOnAny.length === 0,
      panel: (close) => (
        <div className="menu-list">
          {tagsOnAny.map((tag) => (
            <button key={tag} className="menu-item" onClick={() => withFeedback(unassign.mutateAsync({ ids, tag }), feedback, close)}>
              {tag}
            </button>
          ))}
        </div>
      ),
    },
    {
      key: "sweep",
      label: "Set sweep…",
      title: hasJobSweep ? "Some selected runs have a sweep from their job." : "Put the selected runs in a sweep",
      disabled: none || hasJobSweep,
      panel: (close) => (
        <TagInput
          names={sweepNames}
          label="Sweep name"
          onSubmit={(sweep) => withFeedback(setSweep.mutateAsync({ ids, sweep }), feedback, close)}
        />
      ),
    },
  ];
  if (allByHand) {
    actions.push({
      key: "clear-sweep",
      label: "Clear sweep",
      title: "Take the selected runs out of their sweep",
      disabled: setSweep.isPending,
      run: () => withFeedback(setSweep.mutateAsync({ ids, sweep: null }), feedback),
    });
  }
  actions.push({
    key: "hide",
    label: allHidden ? "Unhide" : "Hide",
    title: allHidden ? "Show these runs in the table again" : "Hide these runs from the table; no files are touched",
    disabled: none || setHidden.isPending,
    run: () => withFeedback(setHidden.mutateAsync({ ids, value: !allHidden }), feedback),
  });
  actions.push({
    key: "viewed",
    label: allViewed ? "Mark as not viewed" : "Mark as viewed",
    title: allViewed ? "Show these runs in bold again, as runs not opened yet" : "Stop showing these runs in bold",
    disabled: none || setViewed.isPending,
    menuOnly: true,
    run: () => withFeedback(setViewed.mutateAsync({ ids, value: !allViewed }), feedback),
  });
  if (desktop) {
    const copy = (r: Run) => (r.local ? "its folder in the training logs" : `its copy from ${r.source}`);
    actions.push({
      key: "folder",
      label: "Show in folder",
      title:
        ids.length !== 1
          ? "Select one run to open its folder"
          : `Open ${copy(selectedRuns[0])} in the file manager on the desktop the dashboard runs on (on its screen, also when this page is viewed from another computer)`,
      disabled: ids.length !== 1 || openFolder.isPending,
      menuOnly: true,
      run: () => withFeedback(openFolder.mutateAsync({ runId: ids[0], what: "run" }), feedback),
    });
  }
  actions.push(
    {
      key: "delete",
      label: "Delete…",
      title:
        deleteBlocked ??
        (selectedRuns.some((r) => r.local)
          ? "Take these runs out of the dashboard; folders of runs trained on this computer move to the trash and are removed later"
          : "Take these runs out of the dashboard and the sync; their files here are removed later"),
      disabled: none || deleteBlocked !== null || deleteRuns.isPending,
      style: "danger",
      run: confirmDelete,
    },
    {
      key: "compare",
      label: "Compare",
      title: "Compare two or more selected runs",
      disabled: ids.length < 2,
      style: "primary",
      run: () => navigate(compareUrl(ids)),
    },
  );
  return actions;
}
