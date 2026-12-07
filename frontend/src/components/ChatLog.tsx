import { lazy, Suspense, useLayoutEffect, useRef } from "react";
import type { ChatLogLine } from "../api/types";

const NoteMarkdown = lazy(() => import("./NoteMarkdown"));

const STICK_PX = 40; // scrolled up further than this: new lines do not pull the log down

function Line({ line }: { line: ChatLogLine }) {
  switch (line.kind) {
    case "prompt":
      return (
        <div className="chat-line chat-line--prompt">
          <div className="chat-prompt-text">{line.text}</div>
          {line.context !== "" && (
            <div className="chat-prompt-context">{line.context}</div>
          )}
        </div>
      );
    case "text":
      return (
        <div className="chat-line chat-line--text">
          <Suspense fallback={<p className="muted">{line.text}</p>}>
            <NoteMarkdown text={line.text} />
          </Suspense>
        </div>
      );
    case "error":
      return <div className="chat-line chat-line--error">{line.text}</div>;
    default:
      return (
        <div className={`chat-line chat-line--note chat-line--${line.kind}`}>
          {line.text}
        </div>
      );
  }
}

/** The log of a chat. Links into the app (`/run?id=…`) navigate in place and others open in a new
 * tab, both by `NoteMarkdown`. Stays at the end as lines arrive, unless the user scrolled up. */
export function ChatLog({
  log,
  children,
}: {
  log: ChatLogLine[];
  children?: React.ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const atEnd = useRef(true);
  useLayoutEffect(() => {
    const el = ref.current;
    if (el && atEnd.current) el.scrollTop = el.scrollHeight;
  });
  return (
    <div
      className="chat-log"
      ref={ref}
      onScroll={(e) => {
        const el = e.currentTarget;
        atEnd.current =
          el.scrollHeight - el.scrollTop - el.clientHeight <= STICK_PX;
      }}
    >
      {log.map((line, i) => (
        <Line key={i} line={line} />
      ))}
      {children}
    </div>
  );
}
