import { lazy, Suspense, useDeferredValue, useEffect, useRef, useState, type ReactNode, type UIEvent } from "react";
import { errorText, isNoteConflict } from "../api/client";
import { debounced, type Debounced } from "../lib/debounce";
import { noteDrafts } from "../lib/noteDrafts";
import { noteStatus, startingNote, takesServerNote, textToSave } from "../lib/noteSave";
import { sessionValue } from "../lib/sessionValue";
import { Panel } from "./Panel";
import "./NoteEditor.css";

const SAVE_DELAY_MS = 800;

// Loaded on the first preview; with KaTeX it is a large part of the app's code.
const NoteMarkdown = lazy(() => import("./NoteMarkdown"));

/** Edit: the text; Preview: the rendered note; Split: both side by side, the preview following
 * the text as you type and scroll. */
type NoteView = "edit" | "split" | "preview";

const VIEW_LABELS: Record<NoteView, string> = { edit: "Edit", split: "Split", preview: "Preview" };

/** Scrolls `preview` to the same fraction of its height as `source` is scrolled. */
function followScroll(source: HTMLElement, preview: HTMLElement | null) {
  if (preview === null) return;
  const range = source.scrollHeight - source.clientHeight;
  preview.scrollTop = range <= 0 ? 0 : (source.scrollTop / range) * (preview.scrollHeight - preview.clientHeight);
}

/** Whether Split was the last view chosen in an editor that offers it, for the browser tab: such
 * an editor opens in Split again. */
const splitChosen = sessionValue<boolean>("tracker.noteSplit", false, (v): v is boolean => typeof v === "boolean");

/** How the editor saves: a mutation that runs saves one after another (see `useSetNote`). */
export interface NoteSaver {
  /** Save `text`, typed on top of `base.current`; the mutation sets `base.current` to `text` as
   * soon as the server confirms. */
  save: (text: string, base: { current: string }, keepalive: boolean) => Promise<unknown>;
  isPending: boolean;
  isError: boolean;
  error: Error | null;
  reset: () => void;
}

interface Props {
  draftKey: string; // where the unsaved text is kept (`noteDrafts`): the run ID, or `project:<name>`
  note: string; // the note as the server last sent it
  saver: NoteSaver;
  title: ReactNode;
  placeholder: string;
  className?: string;
  startInPreview?: boolean; // open showing the rendered note (when there is one) instead of the editor
  offerSplit?: boolean; // offer Split (text and preview side by side); for an editor with room for it
}

/** A note in Markdown (a run's or a project's). It saves 800 ms after the last keystroke, and when
 * the editor is left: the textarea loses focus, the panel unmounts (another tab or page) or the
 * browser page is hidden or closed. The text being edited is kept here: a refetched note does not
 * replace it, and after a failed save it stays so that the next keystroke or leaving the editor
 * saves it again. Until the server confirms a save, the text is also kept as a draft under
 * `draftKey` (`noteDrafts`), which the editor starts from the next time it opens; a draft from
 * before is shown as "Not saved" until it is saved. Double-clicking the preview opens the editor.
 * With `offerSplit`, "Edit | Split | Preview" picks the view (see `NoteView`); without it one
 * button switches between Edit and Preview.
 * The preview renders Markdown with math (see `NoteMarkdown`).
 *
 * A save tells the server which note the text was typed on. When the note was changed elsewhere
 * since (another browser tab), the server refuses the save; saving then stops until the user
 * picks one of the two texts. An editor with nothing unsaved shows such a changed note at once. */
export function NoteEditor(props: Props) {
  const { draftKey, note, saver, title, placeholder, className, startInPreview = false, offerSplit = false } = props;
  const [start] = useState(() => startingNote(note, noteDrafts.get(draftKey)));
  const [text, setText] = useState(start.text);
  const [savedText, setSavedText] = useState(start.saved);
  const [restored, setRestored] = useState(start.unsaved); // the text is a draft, not typed since
  const [conflict, setConflict] = useState(start.conflict); // the note was changed elsewhere; no saves
  const [view, setViewState] = useState<NoteView>(() => {
    if (offerSplit && splitChosen.get()) return "split";
    return startInPreview && !start.unsaved && start.text.trim() !== "" ? "preview" : "edit";
  });
  const setView = (next: NoteView) => {
    if (offerSplit) splitChosen.set(next === "split");
    setViewState(next);
  };
  // The preview of Split renders a moment behind fast typing rather than slowing it down.
  const shownText = useDeferredValue(text);
  const previewRef = useRef<HTMLDivElement>(null);

  // The same values as refs, for leaving the editor (blur, unmount, pagehide).
  const textRef = useRef(start.text);
  const savedRef = useRef(start.saved); // also the base of the next save; `useSetNote` updates it
  const inFlightRef = useRef<string | null>(null);
  const conflictRef = useRef(start.conflict);
  const setConflicted = (value: boolean) => {
    conflictRef.current = value;
    setConflict(value);
  };

  const markSaved = (value: string) => {
    noteDrafts.clearSaved(draftKey, value);
    savedRef.current = value;
    setSavedText(value);
  };

  // The server's note now equals the editor's text (a save made by this panel before it was
  // opened again, or the draft equals the note): nothing is left to save.
  // Or it was changed elsewhere and nothing typed here is unsaved: the editor shows it.
  useEffect(() => {
    const state = { text: textRef.current, saved: savedRef.current, inFlight: inFlightRef.current };
    if (note !== textRef.current && !takesServerNote(state, note)) return;
    noteDrafts.clearSaved(draftKey, note);
    textRef.current = note;
    savedRef.current = note;
    setText(note);
    setSavedText(note);
    setRestored(false);
    setConflicted(false);
  }, [draftKey, note]);

  const save = (value: string, keepalive = false) => {
    if (conflictRef.current) return Promise.resolve(); // the user decides first; the draft stays
    inFlightRef.current = value;
    return saver
      .save(value, savedRef, keepalive)
      .then(
        () => markSaved(value), // also runs after the panel is gone: the draft is cleared
        (error: unknown) => {
          // Else shown from saver.error. Either way the draft stays.
          if (isNoteConflict(error)) setConflicted(true);
        },
      )
      .finally(() => {
        if (inFlightRef.current === value) inFlightRef.current = null;
      });
  };
  const saveRef = useRef(save);
  useEffect(() => {
    saveRef.current = save;
  });

  // The debouncer and `leave` live as long as the panel and always call the latest `save`.
  // `leave` drops the waiting call and saves the text once if it is neither saved nor being saved,
  // which also retries a failed save. When the page is closed the save is sent with keepalive, so
  // that the browser does not cancel it.
  const debouncer = useRef<Debounced<string> | null>(null);
  const leaveRef = useRef<() => void>(() => {});
  useEffect(() => {
    const d = debounced((value: string) => void saveRef.current(value), SAVE_DELAY_MS);
    const leave = (keepalive: boolean) => {
      d.cancel();
      const value = textToSave({ text: textRef.current, saved: savedRef.current, inFlight: inFlightRef.current });
      if (value !== null) void saveRef.current(value, keepalive);
    };
    const onPageHide = () => leave(true);
    debouncer.current = d;
    leaveRef.current = () => leave(false);
    window.addEventListener("pagehide", onPageHide);
    return () => {
      window.removeEventListener("pagehide", onPageHide);
      leave(false);
    };
  }, []);

  // The two ways out of a conflict. `note` is the server's note: the failed save refetched it.
  const keepMine = () => {
    savedRef.current = note;
    setSavedText(note);
    noteDrafts.set(draftKey, textRef.current, note);
    setConflicted(false);
    setRestored(false);
    void save(textRef.current);
  };
  const takeTheirs = () => {
    debouncer.current?.cancel();
    noteDrafts.discard(draftKey);
    textRef.current = note;
    savedRef.current = note;
    setText(note);
    setSavedText(note);
    setRestored(false);
    setConflicted(false);
    saver.reset();
  };

  const failed = saver.isError && !saver.isPending && !conflict;
  const status = conflict
    ? "Not saved"
    : noteStatus({ text, saved: savedText, pending: saver.isPending, failed, restored });

  const actions = (
    <span className="note-actions">
      <span
        className={status === "Not saved" ? "note-status error" : "note-status"}
        aria-live="polite"
        title={restored ? "Typed earlier and not saved yet; saved when you type or leave the editor" : undefined}
      >
        {status}
      </span>
      {offerSplit ? (
        <span className="button-group" role="group" aria-label="View">
          {(["edit", "split", "preview"] as const).map((v) => (
            <button key={v} className="button" aria-pressed={view === v} onClick={() => setView(v)}>
              {VIEW_LABELS[v]}
            </button>
          ))}
        </span>
      ) : (
        <button className="button" aria-pressed={view === "preview"} onClick={() => setView(view === "preview" ? "edit" : "preview")}>
          {view === "preview" ? "Edit" : "Preview"}
        </button>
      )}
    </span>
  );

  // Split: the preview follows the text's scrolling.
  const onSplitScroll = (e: UIEvent<HTMLTextAreaElement>) => followScroll(e.currentTarget, previewRef.current);
  const rendered = (value: string) =>
    value.trim() === "" ? (
      <p className="muted">No notes yet.</p>
    ) : (
      <Suspense fallback={<p className="muted">Loading preview…</p>}>
        <NoteMarkdown text={value} />
      </Suspense>
    );
  const textarea = () => (
    <textarea
      className="text-input note-textarea"
      aria-label="Note"
      placeholder={placeholder}
      value={text}
      onChange={(e) => {
        textRef.current = e.target.value;
        noteDrafts.set(draftKey, e.target.value, savedRef.current);
        setText(e.target.value);
        setRestored(false);
        debouncer.current?.call(e.target.value);
      }}
      onBlur={() => leaveRef.current()}
      onScroll={view === "split" ? onSplitScroll : undefined}
    />
  );

  return (
    <Panel title={title} actions={actions} className={className ? `note-panel ${className}` : "note-panel"}>
      {failed && saver.error && (
        <div className="message error note-error">Could not save the note: {errorText(saver.error)}</div>
      )}
      {conflict && (
        <div className="note-conflict" role="alert">
          <div className="note-conflict-text">
            This note was changed somewhere else (for example in another tab) after you typed the text below. Your
            text is not saved.
          </div>
          <div className="note-conflict-actions">
            <button className="button" onClick={keepMine}>
              Keep my text
            </button>
            <button className="button" onClick={takeTheirs}>
              Use the other version
            </button>
          </div>
          <details>
            <summary>Show the other version</summary>
            <pre className="note-conflict-other">{note === "" ? "(empty)" : note}</pre>
          </details>
        </div>
      )}
      {view === "preview" && (
        <div className="note-preview" onDoubleClick={() => setView("edit")} title="Double-click to edit">
          {rendered(text)}
        </div>
      )}
      {view === "edit" && textarea()}
      {view === "split" && (
        <div className="note-split">
          {textarea()}
          <div className="note-preview" ref={previewRef} aria-label="Preview">
            {rendered(shownText)}
          </div>
        </div>
      )}
    </Panel>
  );
}
