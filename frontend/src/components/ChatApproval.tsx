import { useState } from "react";
import { ErrorLine } from "./ErrorLine";
import type { ApprovalDecision, PendingApproval } from "../api/types";

const WRITE_PREVIEW_LINES = 20;

const text = (v: unknown): string =>
  typeof v === "string" ? v : (JSON.stringify(v) ?? "");

/** What the tool call will do, in full: the command is never shortened or cut. */
function Details({ pending }: { pending: PendingApproval }) {
  const { tool_name: tool, input } = pending;
  if (tool === "Bash") {
    return (
      <>
        <pre className="chat-approval-pre">{text(input.command)}</pre>
        {typeof input.description === "string" && input.description !== "" && (
          <p className="chat-approval-description">{input.description}</p>
        )}
      </>
    );
  }
  if (tool === "Edit") {
    return (
      <>
        <p className="chat-approval-file">{text(input.file_path)}</p>
        {input.replace_all === true && (
          <p className="chat-approval-every">Replaces every occurrence</p>
        )}
        <pre className="chat-approval-pre">{text(input.old_string)}</pre>
        <span className="muted">→</span>
        <pre className="chat-approval-pre">{text(input.new_string)}</pre>
      </>
    );
  }
  if (tool === "Write") return <WriteDetails input={input} />;
  return (
    <>
      <p className="chat-approval-file">{tool}</p>
      <pre className="chat-approval-pre">{JSON.stringify(input, null, 2)}</pre>
    </>
  );
}

/** The new file's first lines, or all of them on request. */
function WriteDetails({ input }: { input: Record<string, unknown> }) {
  const [all, setAll] = useState(false);
  const lines = text(input.content).split("\n");
  const long = lines.length > WRITE_PREVIEW_LINES;
  const shown = all ? lines : lines.slice(0, WRITE_PREVIEW_LINES);
  return (
    <>
      <p className="chat-approval-file">{text(input.file_path)}</p>
      <pre className="chat-approval-pre">{shown.join("\n")}</pre>
      {long && (
        <div className="chat-approval-more">
          {!all && (
            <span className="muted">
              … {lines.length - WRITE_PREVIEW_LINES} more lines
            </span>
          )}
          <button type="button" className="button" onClick={() => setAll(!all)}>
            {all
              ? `Show the first ${WRITE_PREVIEW_LINES} lines`
              : `Show all ${lines.length} lines`}
          </button>
        </div>
      )}
    </>
  );
}

/** The card for a tool call that waits for the user: what it does, and the three answers. */
export function ChatApproval({
  pending,
  answering,
  error,
  onDismissError,
  onAnswer,
}: {
  pending: PendingApproval;
  answering: boolean; // an answer is on its way: no second one
  error: string | null; // why the last answer failed
  onDismissError: () => void;
  onAnswer: (decision: ApprovalDecision, reason?: string) => void;
}) {
  const [denying, setDenying] = useState(false);
  const [reason, setReason] = useState("");
  return (
    <section className="chat-approval" aria-label="Approval">
      <h3 className="chat-approval-heading">Approve?</h3>
      <Details pending={pending} />
      <div className="chat-approval-buttons">
        <button
          type="button"
          className="button primary"
          disabled={answering}
          onClick={() => onAnswer("approve", undefined)}
        >
          Approve
        </button>
        {pending.like && (
          <button
            type="button"
            className="button"
            disabled={answering}
            onClick={() => onAnswer("approve_all", undefined)}
          >
            Approve all like this
          </button>
        )}
        <button
          type="button"
          className="button danger"
          onClick={() => setDenying(true)}
          disabled={denying || answering}
        >
          Deny
        </button>
      </div>
      {pending.like && pending.like_label !== "" && (
        <p className="chat-approval-like muted">Covers: {pending.like_label}</p>
      )}
      {denying && (
        <form
          className="chat-approval-deny"
          onSubmit={(e) => {
            e.preventDefault();
            onAnswer("deny", reason);
          }}
        >
          <input
            className="text-input"
            aria-label="Reason"
            placeholder="Reason (optional)"
            value={reason}
            autoFocus
            onChange={(e) => setReason(e.target.value)}
          />
          <button type="submit" className="button" disabled={answering}>
            Send
          </button>
        </form>
      )}
      <ErrorLine error={error} onDismiss={onDismissError} />
    </section>
  );
}
