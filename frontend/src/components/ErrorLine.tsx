import "./ErrorLine.css";

/** The server's message for a failed action (see `lib/feedback.ts`), with a button to dismiss it.
 * Nothing without one. */
export function ErrorLine({ error, onDismiss }: { error: string | null; onDismiss: () => void }) {
  if (error === null) return null;
  return (
    <div className="error-line" role="alert">
      <span>{error}</span>
      <button className="error-line-dismiss" onClick={onDismiss} aria-label="Dismiss">
        ×
      </button>
    </div>
  );
}
