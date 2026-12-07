import { useQueryClient } from "@tanstack/react-query";
import { lazy, Suspense, useState } from "react";
import * as api from "../api/client";
import { useSetSweepTakeaway } from "../api/mutations";
import { queryKeys } from "../api/queries";
import "./SweepTakeaway.css";

const NoteMarkdown = lazy(() => import("./NoteMarkdown"));

/** What the sweep found (Markdown), under its description in the sweep info box. Claude writes it
 * from a lab session (over `PATCH /api/sweeps`); here it is read and edited with an explicit Save, since both
 * may change the same text. */
export function SweepTakeaway({ name, takeaway }: { name: string; takeaway: string }) {
  const [draft, setDraft] = useState<string | null>(null); // null: not editing
  const [opening, setOpening] = useState(false);
  const save = useSetSweepTakeaway();
  const queryClient = useQueryClient();

  // The draft starts from the stored text, not the cached one: Claude may have written it since.
  const edit = async () => {
    setOpening(true);
    try {
      const rows = await queryClient.fetchQuery({ queryKey: queryKeys.sweeps, queryFn: api.getSweeps, staleTime: 0 });
      setDraft(rows.find((row) => row.name === name)?.takeaway ?? "");
    } catch {
      setDraft(takeaway); // the server is unreachable: start from what is shown
    } finally {
      setOpening(false);
    }
  };

  if (draft !== null) {
    const submit = () => save.mutate({ name, takeaway: draft }, { onSuccess: () => setDraft(null) });
    return (
      <div className="sweep-takeaway">
        <span className="sweep-takeaway-label">Takeaway</span>
        <textarea
          className="text-input sweep-takeaway-input"
          aria-label="Takeaway"
          value={draft}
          rows={Math.max(3, draft.split("\n").length + 1)}
          onChange={(e) => setDraft(e.target.value)}
          autoFocus
        />
        <span className="sweep-takeaway-actions">
          <button className="button primary" onClick={submit} disabled={save.isPending}>
            Save
          </button>
          <button className="button" onClick={() => { save.reset(); setDraft(null); }}>
            Cancel
          </button>
        </span>
        {save.error && <div className="message error">Could not save the takeaway: {api.errorText(save.error)}</div>}
      </div>
    );
  }
  return (
    <div className="sweep-takeaway">
      <span className="sweep-takeaway-label">Takeaway</span>
      {takeaway.trim() !== "" && (
        <Suspense fallback={<span className="muted">Loading…</span>}>
          <div className="sweep-takeaway-text">
            <NoteMarkdown text={takeaway} />
          </div>
        </Suspense>
      )}
      <span className="sweep-takeaway-actions">
        <button className="button" onClick={() => void edit()} disabled={opening}>
          {takeaway.trim() === "" ? "Add takeaway" : "Edit"}
        </button>
      </span>
    </div>
  );
}
