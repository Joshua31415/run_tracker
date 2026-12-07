import { lazy, Suspense } from "react";
import { Link } from "react-router-dom";
import { errorText } from "../api/client";
import { useRenderFixes } from "../api/hooks";
import type { RenderFix } from "../api/types";
import { formatStarted, plural } from "../lib/format";
import { usePageTitle } from "../lib/pageTitle";
import "./RenderFixesPage.css";

const NoteMarkdown = lazy(() => import("../components/NoteMarkdown"));

const STATUS_TEXT: Record<RenderFix["status"], string> = {
  running: "Claude is investigating",
  fixed: "Fix on a branch",
  "not fixed": "No code change",
  failed: "Investigation failed",
  interrupted:
    "Interrupted (the server stopped); tried again after the next render",
};

/** One investigation: the error, what Claude found, and the branches with the command that applies each. */
function FixCard({ fix }: { fix: RenderFix }) {
  const branches = Object.entries(fix.branches ?? {});
  return (
    <article
      className={`render-fix render-fix-${fix.status.replace(" ", "-")}`}
    >
      <header className="render-fix-head">
        <span className="render-fix-status">
          {STATUS_TEXT[fix.status] ?? fix.status}
        </span>
        {fix.verified && (
          <span className="render-fix-verified">
            verified with a test render
          </span>
        )}
        <span className="muted">
          {formatStarted(fix.started_at)} · {fix.model}
          {fix.cost_usd != null && ` · $${fix.cost_usd.toFixed(2)}`} · {fix.id}
        </span>
      </header>
      {fix.summary && <p className="render-fix-summary">{fix.summary}</p>}
      {fix.failure && <p className="render-fix-failure">{fix.failure}</p>}
      <details>
        <summary>
          Error of {plural(fix.checkpoints.length, "checkpoint")}
          {fix.cause && ` · cause: ${fix.cause}`}
        </summary>
        <pre className="render-fix-error">{fix.error}</pre>
        <ul className="render-fix-runs">
          {fix.checkpoints.map((c) => (
            <li key={`${c.run_id} ${c.checkpoint}`}>
              <Link to={`/run?id=${encodeURIComponent(c.run_id)}`}>
                {c.run_id}
              </Link>{" "}
              @ {c.checkpoint}
            </li>
          ))}
        </ul>
      </details>
      {fix.diagnosis && (
        <details open={fix.status === "fixed"}>
          <summary>Diagnosis</summary>
          <div className="render-fix-diagnosis">
            <Suspense fallback={<p className="muted">Loading…</p>}>
              <NoteMarkdown text={fix.diagnosis} />
            </Suspense>
          </div>
          {fix.verification && (
            <p className="muted">Check: {fix.verification}</p>
          )}
        </details>
      )}
      {branches.map(([name, b]) => (
        <div key={name} className="render-fix-branch">
          <div>
            {name}: branch <code>{b.branch}</code> in <code>{b.repo}</code>
          </div>
          <div className="muted">
            To apply it to the checkout (its uncommitted changes stay):
          </div>
          <pre className="render-fix-command">{b.apply}</pre>
          {b.hook_failure && (
            <div className="render-fix-failure">
              The checkout's commit hooks refused it: {b.hook_failure}
            </div>
          )}
        </div>
      ))}
      {fix.follow_up && (
        <p className="render-fix-follow-up">To do: {fix.follow_up}</p>
      )}
    </article>
  );
}

/** `/render-fixes`: Claude's investigations of renders that failed `max_attempts` times, the newest
 * first (see docs/rendering.md, "Fixes by Claude"). */
export function RenderFixesPage() {
  const fixes = useRenderFixes();
  usePageTitle("Render fixes");
  if (fixes.isError)
    return <p className="render-fixes-page">{errorText(fixes.error)}</p>;
  if (!fixes.data) return <p className="render-fixes-page muted">Loading…</p>;
  const { enabled, running, current } = fixes.data;
  return (
    <div className="render-fixes-page">
      <h2 className="render-fixes-title">Render fixes</h2>
      {!enabled && (
        <p className="muted">Off: config.toml has no [render.fix] section.</p>
      )}
      {running && (
        <p className="render-fixes-running">
          {current
            ? `Claude is investigating: ${current}`
            : "Looking for renders that failed repeatedly…"}
        </p>
      )}
      {fixes.data.fixes.length === 0 && (
        <p className="muted">
          No investigations yet. One starts when a checkpoint's render failed
          max_attempts times.
        </p>
      )}
      {fixes.data.fixes.map((fix) => (
        <FixCard key={fix.id} fix={fix} />
      ))}
    </div>
  );
}
