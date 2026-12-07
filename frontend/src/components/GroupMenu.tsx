import { useState, type FormEvent } from "react";
import {
  useCreateGroup,
  useDeleteGroup,
  useDeleteTag,
  useFileSweep,
  useMoveGroup,
  useMoveItems,
  useRenameSweep,
  useRenameTag,
  useSetSweepDescription,
  useUpdateGroup,
} from "../api/hooks";
import type { Group, Tag } from "../api/types";
import { withFeedback, type ActionFeedback } from "../lib/feedback";
import { plural } from "../lib/format";
import { groupOfSweep, subtree, type Dragged, type SweepTree } from "../lib/sweepTree";
import "./GroupMenu.css";
import { Popover } from "./Popover";

interface FieldsFormProps {
  name?: string; // shown as a name field when given
  description?: string; // shown as a description field when given
  submitLabel: string;
  pending: boolean;
  onSubmit: (fields: { name: string; description: string }) => void;
  onCancel: () => void;
}

/** A name and/or description form. An empty name cannot be submitted. */
export function FieldsForm({ name, description, submitLabel, pending, onSubmit, onCancel }: FieldsFormProps) {
  const [nameText, setNameText] = useState(name ?? "");
  const [descriptionText, setDescriptionText] = useState(description ?? "");
  const submit = (e: FormEvent) => {
    e.preventDefault();
    onSubmit({ name: nameText.trim(), description: descriptionText });
  };
  return (
    <form className="popover-form" onSubmit={submit}>
      {name !== undefined && (
        <input
          className="text-input"
          autoFocus
          placeholder="Name"
          aria-label="Name"
          value={nameText}
          onChange={(e) => setNameText(e.target.value)}
        />
      )}
      {description !== undefined && (
        <textarea
          className="text-input"
          autoFocus={name === undefined}
          placeholder="Description (optional)"
          aria-label="Description"
          value={descriptionText}
          onChange={(e) => setDescriptionText(e.target.value)}
        />
      )}
      <div className="form-buttons">
        <button type="button" className="button" onClick={onCancel}>
          Cancel
        </button>
        <button type="submit" className="button primary" disabled={pending || (name !== undefined && nameText.trim() === "")}>
          {submitLabel}
        </button>
      </div>
    </form>
  );
}

interface GroupMenuProps {
  group: Group;
  tree: SweepTree;
  feedback: ActionFeedback;
  selection: Dragged | null; // the movable selection when this row is selected with 2+ movable items, else null
  onCreated: (parentId: number) => void; // after "New subgroup…" made a group inside this one
  onDeleted: () => void;
}

/** "⋯" on a sidebar group: New subgroup…, Rename, Edit description, Move to…, Delete…. Deleting
 * asks first; its subgroups and sweeps move up a level and no run is touched. With a `selection`,
 * "Move to…" reads "Move N items to…" and moves all of it. */
export function GroupMenu(props: GroupMenuProps) {
  return (
    <Popover label="⋯" buttonClassName="row-menu-button" title={`Edit the group ${props.group.name}`}>
      {(close) => <GroupMenuPanel {...props} close={close} />}
    </Popover>
  );
}

function GroupMenuPanel({ group, tree, feedback, selection, onCreated, onDeleted, close }: GroupMenuProps & { close: () => void }) {
  const [mode, setMode] = useState<"menu" | "subgroup" | "rename" | "describe" | "move">("menu");
  const create = useCreateGroup();
  const update = useUpdateGroup();
  const move = useMoveGroup();
  const remove = useDeleteGroup();
  const moveItems = useMoveItems();

  if (mode === "move" && selection !== null) {
    return <MoveSelectionPanel tree={tree} selection={selection} feedback={feedback} move={moveItems} close={close} />;
  }
  if (mode === "subgroup") {
    return (
      <FieldsForm
        name=""
        description=""
        submitLabel="Create"
        pending={create.isPending}
        onCancel={close}
        onSubmit={(f) =>
          withFeedback(create.mutateAsync({ ...f, parentId: group.id }), feedback, () => {
            close();
            onCreated(group.id);
          })}
      />
    );
  }
  if (mode === "move") {
    return (
      <MoveToPanel
        tree={tree}
        current={group.parent_id}
        exclude={subtree(tree, group.id)}
        onPick={(parentId) => withFeedback(move.mutateAsync({ id: group.id, parentId }), feedback, close)}
      />
    );
  }
  if (mode !== "menu") {
    return (
      <FieldsForm
        name={mode === "rename" ? group.name : undefined}
        description={mode === "describe" ? group.description : undefined}
        submitLabel="Save"
        pending={update.isPending}
        onCancel={close}
        onSubmit={(f) => {
          if (mode === "rename" ? f.name === group.name : f.description === group.description) return close();
          const change = mode === "rename" ? { name: f.name } : { description: f.description };
          withFeedback(update.mutateAsync({ id: group.id, ...change }), feedback, close);
        }}
      />
    );
  }
  const confirmDelete = () => {
    const text = `Delete the group "${group.name}"?\n\nIts subgroups and sweeps move up one level; no runs are touched.`;
    if (!window.confirm(text)) return;
    withFeedback(remove.mutateAsync(group.id), feedback, () => {
      close();
      onDeleted();
    });
  };
  return (
    <div className="menu-list">
      <button className="menu-item" onClick={() => setMode("subgroup")}>
        New subgroup…
      </button>
      <button className="menu-item" onClick={() => setMode("rename")}>
        Rename
      </button>
      <button className="menu-item" onClick={() => setMode("describe")}>
        Edit description
      </button>
      <button className="menu-item" onClick={() => setMode("move")}>
        {moveLabel(selection)}
      </button>
      <button className="menu-item danger" disabled={remove.isPending} onClick={confirmDelete}>
        Delete…
      </button>
    </div>
  );
}

interface SweepMenuProps {
  name: string;
  tree: SweepTree;
  canRename: boolean; // false when a run names the sweep in its job script
  renameHint: string; // why Rename is disabled
  feedback: ActionFeedback;
  selection: Dragged | null; // the movable selection when this row is selected with 2+ movable items, else null
  onRenamed: (name: string) => void;
}

/** "⋯" on a sidebar sweep: Move to…, Edit description (the dashboard's own, shown after the
 * job-script texts), Rename (only a sweep set by hand on every run). With a `selection`,
 * "Move to…" reads "Move N items to…" and moves all of it. */
export function SweepMenu(props: SweepMenuProps) {
  return (
    <Popover label="⋯" buttonClassName="row-menu-button" title={`Edit the sweep ${props.name}`}>
      {(close) => <SweepMenuPanel {...props} close={close} />}
    </Popover>
  );
}

function SweepMenuPanel(props: SweepMenuProps & { close: () => void }) {
  const { name, tree, canRename, renameHint, feedback, selection, onRenamed, close } = props;
  const [mode, setMode] = useState<"menu" | "move" | "describe" | "rename">("menu");
  const file = useFileSweep();
  const describe = useSetSweepDescription();
  const rename = useRenameSweep();
  const moveItems = useMoveItems();
  const description = tree.sweepRows.get(name)?.description ?? "";

  if (mode === "move" && selection !== null) {
    return <MoveSelectionPanel tree={tree} selection={selection} feedback={feedback} move={moveItems} close={close} />;
  }
  if (mode === "move") {
    return (
      <MoveToPanel
        tree={tree}
        current={groupOfSweep(tree, name)}
        exclude={NO_GROUPS}
        onPick={(groupId) => withFeedback(file.mutateAsync({ name, groupId }), feedback, close)}
      />
    );
  }
  if (mode === "describe") {
    return (
      <FieldsForm
        description={description}
        submitLabel="Save"
        pending={describe.isPending}
        onCancel={close}
        onSubmit={(f) => {
          if (f.description === description) return close();
          withFeedback(describe.mutateAsync({ name, description: f.description }), feedback, close);
        }}
      />
    );
  }
  if (mode === "rename") {
    return (
      <FieldsForm
        name={name}
        submitLabel="Save"
        pending={rename.isPending}
        onCancel={close}
        onSubmit={(f) => {
          if (f.name === name) return close();
          withFeedback(rename.mutateAsync({ oldName: name, newName: f.name }), feedback, () => {
            close();
            onRenamed(f.name);
          });
        }}
      />
    );
  }
  return (
    <div className="menu-list">
      <button className="menu-item" onClick={() => setMode("move")}>
        {moveLabel(selection)}
      </button>
      <button className="menu-item" onClick={() => setMode("describe")}>
        Edit description
      </button>
      <button
        className="menu-item"
        disabled={!canRename}
        title={canRename ? undefined : renameHint}
        onClick={() => setMode("rename")}
      >
        Rename
      </button>
    </div>
  );
}

const NO_GROUPS = new Set<number>();

const moveLabel = (selection: Dragged | null) =>
  selection === null ? "Move to…" : `Move ${selection.groups.length + selection.sweeps.length} items to…`;

/** "Move N items to…": the target list leaves out every moved group and everything below it, and
 * disables the current place only when every item is already there. One request, all or none. */
function MoveSelectionPanel({ tree, selection, feedback, move, close }: {
  tree: SweepTree;
  selection: Dragged;
  feedback: ActionFeedback;
  move: ReturnType<typeof useMoveItems>;
  close: () => void;
}) {
  const exclude = new Set<number>();
  for (const id of selection.groups) for (const g of subtree(tree, id)) exclude.add(g);
  const places = new Set<number | null>([
    ...selection.groups.map((id) => tree.groups.get(id)?.parent_id ?? null),
    ...selection.sweeps.map((name) => groupOfSweep(tree, name)),
  ]);
  const current = places.size === 1 ? [...places][0] : undefined;
  return (
    <MoveToPanel
      tree={tree}
      current={current}
      exclude={exclude}
      onPick={(parentId) =>
        withFeedback(move.mutateAsync({ groups: selection.groups, sweeps: selection.sweeps, parentId }), feedback, close)}
    />
  );
}

interface MoveToPanelProps {
  tree: { childGroups: Map<number | null, { id: number; name: string }[]> }; // the sweep tree, or the projects' (`ProjectTree`)
  current: number | null | undefined; // where the group or sweep is now (null: the top level; undefined: not one place); disabled
  exclude: Set<number>; // groups not offered: a group and its descendants, for moving that group
  onPick: (groupId: number | null) => void;
}

/** "Move to…": "Top level", then every group as a tree, indented by its depth. */
export function MoveToPanel({ tree, current, exclude, onPick }: MoveToPanelProps) {
  const choices: { id: number | null; label: string; depth: number }[] = [{ id: null, label: "Top level", depth: 0 }];
  const add = (parent: number | null, depth: number) => {
    for (const g of tree.childGroups.get(parent) ?? []) {
      if (exclude.has(g.id)) continue;
      choices.push({ id: g.id, label: g.name, depth });
      add(g.id, depth + 1);
    }
  };
  add(null, 0);
  return (
    <div className="menu-list">
      {choices.map((c) => (
        <button
          key={c.id ?? "top"}
          className="menu-item"
          style={c.depth > 0 ? { paddingLeft: 6 + c.depth * 12 } : undefined}
          disabled={current !== undefined && c.id === current}
          onClick={() => onPick(c.id)}
        >
          {c.label}
        </button>
      ))}
    </div>
  );
}

/** "+" at the sidebar's Sweeps heading: a new group at the top level. */
export function NewGroupButton({ feedback }: { feedback: ActionFeedback }) {
  const create = useCreateGroup();
  return (
    <Popover label="+" buttonClassName="row-menu-button" title="New group">
      {(close) => (
        <FieldsForm
          name=""
          description=""
          submitLabel="Create"
          pending={create.isPending}
          onCancel={close}
          onSubmit={(f) => withFeedback(create.mutateAsync({ ...f, parentId: null }), feedback, close)}
        />
      )}
    </Popover>
  );
}

interface TagMenuProps {
  tag: Tag;
  feedback: ActionFeedback;
  onRenamed: (name: string) => void;
  onDeleted: () => void;
}

/** "⋯" on a sidebar tag: Rename, Delete…. Deleting asks first; it removes the tag from its runs. */
export function TagMenu(props: TagMenuProps) {
  return (
    <Popover label="⋯" buttonClassName="row-menu-button" title={`Edit the tag ${props.tag.name}`}>
      {(close) => <TagMenuPanel {...props} close={close} />}
    </Popover>
  );
}

function TagMenuPanel({ tag, feedback, onRenamed, onDeleted, close }: TagMenuProps & { close: () => void }) {
  const [renaming, setRenaming] = useState(false);
  const rename = useRenameTag();
  const remove = useDeleteTag();

  if (renaming) {
    return (
      <FieldsForm
        name={tag.name}
        submitLabel="Save"
        pending={rename.isPending}
        onCancel={close}
        onSubmit={(f) => {
          if (f.name === tag.name) return close();
          withFeedback(rename.mutateAsync({ oldName: tag.name, newName: f.name }), feedback, () => {
            close();
            onRenamed(f.name);
          });
        }}
      />
    );
  }
  const confirmDelete = () => {
    const text = `Delete the tag "${tag.name}"?\n\nIt is removed from ${plural(tag.count, "run")}; the runs are not deleted.`;
    if (!window.confirm(text)) return;
    withFeedback(remove.mutateAsync(tag.name), feedback, () => {
      close();
      onDeleted();
    });
  };
  return (
    <div className="menu-list">
      <button className="menu-item" onClick={() => setRenaming(true)}>
        Rename
      </button>
      <button className="menu-item danger" disabled={remove.isPending} onClick={confirmDelete}>
        Delete…
      </button>
    </div>
  );
}
