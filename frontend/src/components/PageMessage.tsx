import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { runsHomeUrl } from "../lib/lastRunsView";

/** A page that shows only a message (no run given, nothing found, failed to load) and a link
 * back to the runs table as it was last shown. */
export function PageMessage({ children, error = false }: { children: ReactNode; error?: boolean }) {
  return (
    <main className="page">
      <p className={error ? "message error" : "message"}>
        {children} <Link to={runsHomeUrl()}>Back to runs</Link>
      </p>
    </main>
  );
}
