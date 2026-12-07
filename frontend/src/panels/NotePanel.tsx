import { useSetNote } from "../api/hooks";
import { NoteEditor } from "../components/NoteEditor";

interface Props {
  runId: string;
  note: string; // the run's note as the server last sent it
}

/** The run's note (see `NoteEditor`); its unsaved text is kept under the run ID. */
export function NotePanel({ runId, note }: Props) {
  const setNote = useSetNote();
  const saver = {
    save: (text: string, base: { current: string }, keepalive: boolean) =>
      setNote.mutateAsync({ id: runId, text, base, keepalive }),
    isPending: setNote.isPending,
    isError: setNote.isError,
    error: setNote.error,
    reset: setNote.reset,
  };
  return (
    <NoteEditor
      draftKey={runId}
      note={note}
      saver={saver}
      title="Notes"
      placeholder="Notes for this run, in Markdown. Saved as you type."
    />
  );
}
