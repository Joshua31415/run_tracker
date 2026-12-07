import { useState, type KeyboardEvent } from "react";
import { useAssignTag, useTags, useUnassignTag } from "../api/hooks";
import { withFeedback, type ActionFeedback } from "../lib/feedback";
import { tagToSubmit } from "../lib/tags";
import { Popover } from "./Popover";
import "./TagEditor.css";

const MAX_SUGGESTIONS = 8;

interface TagInputProps {
  names: string[]; // every existing name, for the suggestions
  exclude?: string[]; // tags not to suggest, e.g. the ones the run already has
  onSubmit: (name: string) => void;
  label?: string; // what the input is for, as its placeholder and accessible name
}

/** A text input that suggests existing names (of tags, or of sweeps) as you type. Enter submits the
 * highlighted suggestion (arrow keys move it) or else the typed name, which is new if no existing
 * name matches; a name that matches an existing one ignoring case is submitted in its spelling. */
export function TagInput({ names, exclude = [], onSubmit, label = "Tag name" }: TagInputProps) {
  const placeholder = `${label}…`;
  const [text, setText] = useState("");
  const [highlight, setHighlight] = useState(-1);
  const q = text.trim().toLowerCase();
  const suggestions = names
    .filter((name) => !exclude.includes(name) && name.toLowerCase().includes(q))
    .slice(0, MAX_SUGGESTIONS);
  const isNew = q !== "" && !names.some((n) => n.toLowerCase() === q);

  const submit = (name: string) => {
    if (name.trim() === "") return;
    onSubmit(name.trim());
    setText("");
    setHighlight(-1);
  };
  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const step = e.key === "ArrowDown" ? 1 : -1;
      setHighlight((h) => Math.max(-1, Math.min(suggestions.length - 1, h + step)));
    } else if (e.key === "Enter") {
      e.preventDefault();
      const highlighted = highlight >= 0 && highlight < suggestions.length ? suggestions[highlight] : undefined;
      const name = tagToSubmit(text, names, highlighted);
      if (name !== null) submit(name);
    }
  };

  return (
    <div className="tag-input">
      <input
        className="text-input"
        autoFocus
        placeholder={placeholder}
        aria-label={label}
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          setHighlight(-1);
        }}
        onKeyDown={onKeyDown}
      />
      {suggestions.length > 0 && (
        <div className="menu-list" role="listbox">
          {suggestions.map((name, i) => (
            <button
              key={name}
              role="option"
              aria-selected={i === highlight}
              className={i === highlight ? "menu-item highlighted" : "menu-item"}
              onMouseDown={(e) => e.preventDefault()} // keep the input focused
              onClick={() => submit(name)}
            >
              {name}
            </button>
          ))}
        </div>
      )}
      {isNew && <div className="muted tag-input-hint">Enter creates “{text.trim()}”</div>}
    </div>
  );
}

interface TagEditorProps {
  runId: string;
  tags: string[]; // the run's tags
  feedback: ActionFeedback;
}

/** The run's tags as chips with a remove button, and "+ tag" to add an existing or a new tag. */
export function TagEditor({ runId, tags, feedback }: TagEditorProps) {
  const allTags = useTags();
  const assign = useAssignTag();
  const unassign = useUnassignTag();

  return (
    <span className="tag-editor">
      {tags.map((t) => (
        <span key={t} className="tag-chip">
          {t}
          <button
            className="tag-chip-remove"
            title={`Remove the tag ${t} from this run`}
            aria-label={`Remove tag ${t}`}
            onClick={() => withFeedback(unassign.mutateAsync({ ids: [runId], tag: t }), feedback)}
          >
            ×
          </button>
        </span>
      ))}
      <Popover label="+ tag" buttonClassName="button tag-add-button" title="Add a tag">
        {() => (
          <TagInput
            names={(allTags.data ?? []).map((t) => t.name)}
            exclude={tags}
            onSubmit={(name) => withFeedback(assign.mutateAsync({ ids: [runId], tag: name }), feedback)}
          />
        )}
      </Popover>
    </span>
  );
}
