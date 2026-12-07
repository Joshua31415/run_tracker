import { useId, useState, type ReactNode } from "react";
import { errorText } from "../api/client";
import { useDescribeStatus, useKeys, useVaryingKeys } from "../api/hooks";
import { columnLabel, DESCRIPTION_COLUMN, SWEEP_COLUMN } from "../lib/format";
import { SCALAR_STATS, scalarColumn, type ScalarStat } from "../lib/scalarStats";
import "./ColumnPicker.css";
import { Popover } from "./Popover";

const MAX_SHOWN = 200; // per list; the filter narrows the rest

/** The columns that are neither scalars nor config keys, with their labels in the list. */
const OTHER_COLUMNS: Record<string, string> = {
  [SWEEP_COLUMN]: "Sweep",
  [DESCRIPTION_COLUMN]: "Description (by Claude)",
};

interface Props {
  columns: string[];
  onToggle: (column: string) => void; // adds the column at the end, or removes it
  experiment?: string; // the experiment the table is filtered by: "Differ between runs" is within it
  disabled?: boolean; // while a change is being saved
}

interface OptionProps {
  column: string;
  label: string;
  checked: boolean;
  disabled: boolean;
  onToggle: (c: string) => void;
}

function Option({ column, label, checked, disabled, onToggle }: OptionProps) {
  return (
    <label className="column-option" title={column}>
      <input type="checkbox" checked={checked} disabled={disabled} onChange={() => onToggle(column)} />
      {label}
    </label>
  );
}

interface ScalarOptionProps {
  tag: string;
  columns: string[];
  disabled: boolean;
  onToggle: (c: string) => void;
}

/** A scalar tag with a choice of the value its column shows; the box adds or removes the column
 * of the chosen value, so several values of one tag can be shown. The choice starts at the first
 * value already shown, else the latest. */
function ScalarOption({ tag, columns, disabled, onToggle }: ScalarOptionProps) {
  const [value, setValue] = useState<ScalarStat>(
    () => SCALAR_STATS.find((s) => columns.includes(scalarColumn(s.kind, tag)))?.kind ?? "last",
  );
  const column = scalarColumn(value, tag);
  return (
    <div className="column-option scalar-option">
      <label title={column}>
        <input type="checkbox" checked={columns.includes(column)} disabled={disabled} onChange={() => onToggle(column)} />
        {tag}
      </label>
      <select
        className="scalar-value"
        aria-label={`Value of ${tag}`}
        title="The value the column shows"
        value={value}
        onChange={(e) => setValue(e.target.value as ScalarStat)}
      >
        {SCALAR_STATS.map((s) => (
          <option key={s.kind} value={s.kind}>
            {s.label}
          </option>
        ))}
      </select>
    </div>
  );
}

interface SectionProps {
  heading: string;
  title?: string;
  names: string[]; // already filtered
  children: (name: string) => ReactNode;
}

/** A heading with the number of names, then the first `MAX_SHOWN` of them. */
function Section({ heading, title, names, children }: SectionProps) {
  const id = useId();
  return (
    <div role="group" aria-labelledby={id}>
      <h5 className="small-heading" id={id} title={title}>
        {heading} <span className="muted">({names.length})</span>
      </h5>
      {names.slice(0, MAX_SHOWN).map(children)}
      {names.length > MAX_SHOWN && <div className="muted">{names.length - MAX_SHOWN} more; type to narrow</div>}
    </div>
  );
}

/** "Columns" button with a filterable list of the columns that can be added: first the config
 * keys whose values differ between runs (of the experiment the table is filtered by, else of all
 * runs; left out when the server cannot say), then the run's sweep and the description Claude wrote
 * of each run (only when descriptions are on), every scalar tag (its latest value, max, min or mean of the last 100
 * points) and every config key. Selecting one adds the column, unselecting it removes it. "Shown"
 * lists the table's columns by their labels (`columnLabel`), with the column ID as the tooltip.
 * The boxes are disabled while a change is saved, so that two changes are not both made to the
 * same list. */
export function ColumnPicker({ columns, onToggle: toggle, experiment, disabled = false }: Props) {
  const [filter, setFilter] = useState("");
  const keys = useKeys();
  const varying = useVaryingKeys(experiment);
  const describe = useDescribeStatus();

  const q = filter.trim().toLowerCase();
  const matching = (names: string[]) => names.filter((n) => n.toLowerCase().includes(q));
  const otherColumns = Object.keys(OTHER_COLUMNS).filter(
    (c) => (c !== DESCRIPTION_COLUMN || describe.data?.enabled) && OTHER_COLUMNS[c].toLowerCase().includes(q),
  );
  const configOption = (key: string) => (
    <Option
      key={key}
      column={`config:${key}`}
      label={key}
      checked={columns.includes(`config:${key}`)}
      disabled={disabled}
      onToggle={toggle}
    />
  );

  return (
    <Popover label="Columns ▾" className="column-picker-panel">
      {() => (
        <>
          <input
            className="text-input"
            autoFocus
            placeholder="Filter keys…"
            aria-label="Filter keys"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
          <div className="column-picker-list">
            {varying.data && (
              <Section
                heading="Differ between runs"
                title={`Config keys whose values are not the same in all runs${experiment === undefined ? "" : ` of ${experiment}`}`}
                names={matching(varying.data)}
              >
                {configOption}
              </Section>
            )}
            {columns.length > 0 && (
              <>
                <h5 className="small-heading">Shown</h5>
                {columns.map((c) => (
                  <Option key={c} column={c} label={columnLabel(c)} checked disabled={disabled} onToggle={toggle} />
                ))}
              </>
            )}
            <Section heading="Other" names={otherColumns}>
              {(c) => (
                <Option
                  key={c}
                  column={c}
                  label={OTHER_COLUMNS[c]}
                  checked={columns.includes(c)}
                  disabled={disabled}
                  onToggle={toggle}
                />
              )}
            </Section>
            {keys.isPending && <div className="muted">Loading keys…</div>}
            {keys.isError && <div className="message error">Could not load keys: {errorText(keys.error)}</div>}
            {keys.data && (
              <Section heading="Scalars" names={matching(keys.data.scalar_tags)}>
                {(tag) => <ScalarOption key={tag} tag={tag} columns={columns} disabled={disabled} onToggle={toggle} />}
              </Section>
            )}
            {keys.data && (
              <Section heading="Config" names={matching(keys.data.config_keys)}>
                {configOption}
              </Section>
            )}
          </div>
        </>
      )}
    </Popover>
  );
}
