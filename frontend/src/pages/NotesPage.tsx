import { Link, useSearchParams } from "react-router-dom";
import { errorText } from "../api/client";
import { useExperimentNote, useExperimentNotes, useRuns, useSetExperimentNote } from "../api/hooks";
import type { ExperimentNote } from "../api/types";
import { NoteEditor } from "../components/NoteEditor";
import { ALL_RUNS, filterToParams } from "../lib/runFilters";
import { formatUnixTime, projectNotesUrl } from "../lib/format";
import { usePageTitle } from "../lib/pageTitle";
import "../components/Sidebar.css";
import "./NotesPage.css";

/** The draft key of a project's note in `noteDrafts` (run IDs never start with it). */
const projectNoteKey = (experiment: string) => `project:${experiment}`;

/** `/notes?experiment=`: one note per project, Markdown, for findings and ideas. On the left every
 * project (those with runs, and those with a note whose runs are gone), the ones with a note
 * marked; on the right the chosen project's note. It opens rendered when it has text; "Edit" or a
 * double-click edits it, and it saves as you type (see `NoteEditor`). */
export function NotesPage() {
  const [searchParams] = useSearchParams();
  const experiment = searchParams.get("experiment") ?? "";
  const runs = useRuns([]);
  const notes = useExperimentNotes();
  usePageTitle(experiment === "" ? "Notes" : `Notes · ${experiment}`);

  const loadError = runs.error ?? notes.error;
  const withNote = new Map((notes.data ?? []).map((n) => [n.experiment, n.updated_at]));
  const projects = [
    ...new Set([...(runs.data ?? []).map((r) => r.experiment), ...withNote.keys(), ...(experiment ? [experiment] : [])]),
  ].sort();

  return (
    <>
      <nav className="sidebar">
        <h4 className="small-heading">Project notes</h4>
        {projects.map((name) => (
          <div key={name} className={`sidebar-row${name === experiment ? " active" : ""}`}>
            <Link className="sidebar-item" to={projectNotesUrl(name)} title={name}>
              <span className="label">{name}</span>
              {withNote.has(name) && (
                <span className="count notes-mark" title={`Has notes, last saved ${formatUnixTime(withNote.get(name) ?? null)}`}>
                  ✎
                </span>
              )}
            </Link>
          </div>
        ))}
        {runs.isPending && <div className="sidebar-empty">Loading…</div>}
        {runs.data && projects.length === 0 && <div className="sidebar-empty">none</div>}
        {loadError && <div className="message error">Could not load the projects: {errorText(loadError)}</div>}
      </nav>
      <main className="page notes-page">
        {experiment === "" ? (
          <p className="message">Pick a project on the left to see its notes.</p>
        ) : (
          <ProjectNote experiment={experiment} />
        )}
      </main>
    </>
  );
}

function ProjectNote({ experiment }: { experiment: string }) {
  const note = useExperimentNote(experiment);
  const runsUrl = `/?${filterToParams(ALL_RUNS, experiment)}`;
  return (
    <>
      <div className="notes-head">
        <h1 className="notes-title">{experiment}</h1>
        <Link to={runsUrl} title="The runs of this project">
          Runs
        </Link>
        <span className="spacer" />
        {note.data && note.data.updated_at !== null && (
          <span className="muted">Last saved {formatUnixTime(note.data.updated_at)}</span>
        )}
      </div>
      {note.isPending && <p className="message">Loading the note…</p>}
      {note.error && <p className="message error">Could not load the note: {errorText(note.error)}</p>}
      {/* Keyed by project: the editor starts from the note (or its draft) once per project. */}
      {note.data && <ProjectNoteEditor key={experiment} note={note.data} />}
    </>
  );
}

function ProjectNoteEditor({ note }: { note: ExperimentNote }) {
  const setNote = useSetExperimentNote();
  const saver = {
    save: (text: string, base: { current: string }, keepalive: boolean) =>
      setNote.mutateAsync({ experiment: note.experiment, text, base, keepalive }),
    isPending: setNote.isPending,
    isError: setNote.isError,
    error: setNote.error,
    reset: setNote.reset,
  };
  return (
    <NoteEditor
      draftKey={projectNoteKey(note.experiment)}
      note={note.text}
      saver={saver}
      title="Notes"
      placeholder={"Findings, ideas and open questions for this project, in Markdown. Saved as you type.\n\nA link to a run: copy its address, e.g. [baseline](/run?id=…)"}
      className="project-note"
      startInPreview
      offerSplit
    />
  );
}
