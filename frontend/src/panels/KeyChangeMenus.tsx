import { useState, type FormEvent, type ReactNode } from "react";
import { errorText } from "../api/client";
import { useLabKeyChanges, useSetKeyDefaults, useSetKeyRenames, useSettings } from "../api/hooks";
import { MISSING, type DiffRow, type KeyDefault, type KeyRename, type LabKeyChanges } from "../api/types";
import { Popover } from "../components/Popover";
import { withFeedback, type ActionFeedback } from "../lib/feedback";
import {
  isOneSided,
  parseValue,
  renameChoices,
  swapRename,
  valueText,
  withDefault,
  withoutDefault,
  withoutRename,
  withRename,
} from "../lib/keyChanges";

/** "Renamed keys ▾": the config keys the code renamed (`settings.config_key_renames`). Runs with
 * an old key are compared as if it had the new name. */
export function RenamedKeys({ feedback }: { feedback: ActionFeedback }) {
  const settings = useSettings();
  const renames = settings.data?.config_key_renames;
  return (
    <Popover
      label="Renamed keys ▾"
      align="right"
      disabled={renames === undefined}
      title="Config keys the code renamed"
      className="key-changes"
    >
      {() => <RenamedKeysPanel renames={renames ?? []} feedback={feedback} />}
    </Popover>
  );
}

function RenamedKeysPanel({ renames, feedback }: { renames: KeyRename[]; feedback: ActionFeedback }) {
  const [old, setOld] = useState("");
  const [renamed, setRenamed] = useState("");
  const save = useSetKeyRenames();
  const busy = save.isPending; // two changes at once could both be made to the same list
  const add = (e: FormEvent) => {
    e.preventDefault();
    const rename = { old: old.trim(), new: renamed.trim() };
    withFeedback(
      save.mutateAsync((current) => withRename(current, rename)),
      feedback,
      () => {
        setOld("");
        setRenamed("");
      },
    );
  };
  return (
    <>
      <div className="muted">
        Runs with the old key are compared as if it had the new name. Old and new ending in .* rename every key under
        them.
      </div>
      <ul className="ignored-keys">
        {renames.map((r) => (
          <li key={r.old}>
            <span>
              <code>{r.old}</code> → <code>{r.new}</code>
            </span>
            <span className="key-change-buttons">
              <button
                className="remove-button"
                aria-label={`Turn around ${r.old} → ${r.new}`}
                title="Turn around: new → old"
                disabled={busy}
                onClick={() =>
                  withFeedback(
                    save.mutateAsync((current) => swapRename(current, r.old)),
                    feedback,
                  )
                }
              >
                ⇄
              </button>
              <button
                className="remove-button"
                aria-label={`Remove ${r.old} → ${r.new}`}
                disabled={busy}
                onClick={() =>
                  withFeedback(
                    save.mutateAsync((current) => withoutRename(current, r.old)),
                    feedback,
                  )
                }
              >
                ×
              </button>
            </span>
          </li>
        ))}
        {renames.length === 0 && <li className="muted">None</li>}
      </ul>
      <LabSection
        items={(lab) =>
          lab.renames.map((r) => ({
            id: r.old,
            text: (
              <>
                <code>{r.old}</code> → <code>{r.new}</code>
              </>
            ),
          }))
        }
      />
      <form className="ignored-keys-add" onSubmit={add}>
        <input
          className="text-input"
          autoFocus
          placeholder="old, e.g. agent.classifier.*"
          aria-label="Old key"
          value={old}
          onChange={(e) => setOld(e.target.value)}
        />
        <input
          className="text-input"
          placeholder="new"
          aria-label="New key"
          value={renamed}
          onChange={(e) => setRenamed(e.target.value)}
        />
        <button type="submit" className="button" disabled={busy || old.trim() === "" || renamed.trim() === ""}>
          Add
        </button>
      </form>
    </>
  );
}

/** "Added keys ▾": the config keys the code added, with the value runs without them count as
 * having (`settings.config_key_defaults`). */
export function AddedKeys({ feedback }: { feedback: ActionFeedback }) {
  const settings = useSettings();
  const defaults = settings.data?.config_key_defaults;
  return (
    <Popover
      label="Added keys ▾"
      align="right"
      disabled={defaults === undefined}
      title="Config keys the code added, and their value in runs from before"
      className="key-changes"
    >
      {() => <AddedKeysPanel defaults={defaults ?? []} feedback={feedback} />}
    </Popover>
  );
}

function AddedKeysPanel({ defaults, feedback }: { defaults: KeyDefault[]; feedback: ActionFeedback }) {
  const [key, setKey] = useState("");
  const [value, setValue] = useState("");
  const save = useSetKeyDefaults();
  const busy = save.isPending;
  const add = (e: FormEvent) => {
    e.preventDefault();
    const item = { key: key.trim(), value: parseValue(value) };
    withFeedback(
      save.mutateAsync((current) => withDefault(current, item)),
      feedback,
      () => {
        setKey("");
        setValue("");
      },
    );
  };
  return (
    <>
      <div className="muted">
        Runs without the key count as having this value, in projects where some run has the key. A value is JSON (0,
        true, [1, 2]) or else text.
      </div>
      <ul className="ignored-keys">
        {defaults.map((d) => (
          <li key={d.key}>
            <span>
              <code>{d.key}</code> = <code>{valueText(d.value)}</code>
            </span>
            <button
              className="remove-button"
              aria-label={`Remove the default of ${d.key}`}
              disabled={busy}
              onClick={() =>
                withFeedback(
                  save.mutateAsync((current) => withoutDefault(current, d.key)),
                  feedback,
                )
              }
            >
              ×
            </button>
          </li>
        ))}
        {defaults.length === 0 && <li className="muted">None</li>}
      </ul>
      <LabSection
        items={(lab) =>
          lab.defaults.map((d) => ({
            id: d.key,
            text: (
              <>
                <code>{d.key}</code> = <code>{valueText(d.value)}</code>
              </>
            ),
          }))
        }
      />
      <form className="ignored-keys-add" onSubmit={add}>
        <input
          className="text-input"
          autoFocus
          placeholder="key"
          aria-label="Added key"
          value={key}
          onChange={(e) => setKey(e.target.value)}
        />
        <input
          className="text-input"
          placeholder="value"
          aria-label="Value"
          value={value}
          onChange={(e) => setValue(e.target.value)}
        />
        <button type="submit" className="button" disabled={busy || key.trim() === "" || value.trim() === ""}>
          Add
        </button>
      </form>
    </>
  );
}

interface LabItem {
  id: string;
  text: ReactNode;
}

/** The entries of the lab's record (`items` picks them), read-only, and what could not be read.
 * Nothing when config.toml names no record. */
function LabSection({ items }: { items: (lab: LabKeyChanges) => LabItem[] }) {
  const lab = useLabKeyChanges();
  if (lab.isError) return <div className="message error">Could not load the lab's record: {errorText(lab.error)}</div>;
  if (!lab.data || lab.data.file === null) return null;
  const list = items(lab.data);
  return (
    <>
      <div className="small-heading key-changes-heading" title={lab.data.files.join("\n")}>
        From the lab code
      </div>
      <ul className="ignored-keys">
        {list.map((item) => (
          <li key={item.id}>
            <span>{item.text}</span>
          </li>
        ))}
        {list.length === 0 && <li className="muted">None</li>}
      </ul>
      {lab.data.problems.map((problem) => (
        <div key={problem} className="message error">
          {problem}
        </div>
      ))}
      <div className="muted">
        Recorded in <code>{lab.data.file}</code>. An entry above with the same key wins.
      </div>
    </>
  );
}

interface RowProps {
  row: DiffRow;
  rows: DiffRow[]; // all rows of the diff: the other half of a rename is among them
  runIsNewer: boolean; // the run's key names are taken as the new ones
  feedback: ActionFeedback;
}

/** For a row whose key one side lacks: "Renamed…" pairs it with a key only the other side has,
 * "Default…" gives the value of runs without the key. Nothing for other rows. */
export function DiffRowActions({ row, rows, runIsNewer, feedback }: RowProps) {
  if (!isOneSided(row)) return null;
  const choices = renameChoices(row, rows, runIsNewer);
  return (
    <span className="diff-actions">
      {choices.length > 0 && (
        <Popover
          label="Renamed…"
          buttonClassName="button"
          align="right"
          title="This key was renamed"
          className="key-changes"
        >
          {(close) => <RenameChoices choices={choices} feedback={feedback} close={close} />}
        </Popover>
      )}
      <Popover
        label="Default…"
        buttonClassName="button"
        align="right"
        title="This key was added: the value of runs without it"
        className="key-changes"
      >
        {(close) => <DefaultForm row={row} feedback={feedback} close={close} />}
      </Popover>
    </span>
  );
}

function RenameChoices({
  choices,
  feedback,
  close,
}: {
  choices: KeyRename[];
  feedback: ActionFeedback;
  close: () => void;
}) {
  const save = useSetKeyRenames();
  return (
    <>
      <div className="muted">Compare runs with the old key as if it had the new name:</div>
      <div className="menu-list">
        {choices.map((r) => (
          <button
            key={`${r.old}\n${r.new}`}
            className="menu-item key-change-choice"
            disabled={save.isPending}
            onClick={() =>
              withFeedback(
                save.mutateAsync((current) => withRename(current, r)),
                feedback,
                close,
              )
            }
          >
            <code>{r.old}</code> → <code>{r.new}</code>
            {r.old.endsWith(".*") && <span className="muted"> (whole section)</span>}
          </button>
        ))}
      </div>
      <div className="muted">Wrong way round? Turn it around under "Renamed keys".</div>
    </>
  );
}

function DefaultForm({ row, feedback, close }: { row: DiffRow; feedback: ActionFeedback; close: () => void }) {
  const known = row.value === MISSING ? row.baseline : row.value;
  const [text, setText] = useState(valueText(known));
  const save = useSetKeyDefaults();
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const item = { key: row.key, value: parseValue(text) };
    withFeedback(
      save.mutateAsync((current) => withDefault(current, item)),
      feedback,
      close,
    );
  };
  return (
    <form onSubmit={submit}>
      <div className="muted">
        Runs without <code>{row.key}</code> count as having this value:
      </div>
      <div className="ignored-keys-add">
        <input
          className="text-input"
          autoFocus
          aria-label={`Value of ${row.key} in runs without it`}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <button type="submit" className="button" disabled={save.isPending || text.trim() === ""}>
          Set
        </button>
      </div>
    </form>
  );
}
