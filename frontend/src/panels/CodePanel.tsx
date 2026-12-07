import { useState } from "react";
import { errorText } from "../api/client";
import { useRunCode } from "../api/hooks";
import type { FileDiff, RepoCode, RunCode } from "../api/types";
import { Panel } from "../components/Panel";
import "./CodePanel.css";

const short = (commit: string) => commit.slice(0, 8);

/** The code the run trained with: per repo its base commit and the diff of each changed file. */
export function CodePanel({ runId }: { runId: string }) {
  const code = useRunCode(runId);
  return (
    <Panel title={code.data?.kind === "snapshot" ? `Code · snapshot ${code.data.id}` : "Code"} className="code-panel">
      {code.isPending && <div className="muted">Loading…</div>}
      {code.isError && <div className="message error">Could not load the code: {errorText(code.error)}</div>}
      {code.data === null && (
        <div className="muted">No code recorded for this run. A lab records it with code-snapshot (see docs/code-snapshots.md).</div>
      )}
      {code.data && <CodeView code={code.data} />}
    </Panel>
  );
}

function CodeView({ code }: { code: RunCode }) {
  return (
    <>
      {code.kind === "logged_diff" ? (
        <div className="code-note">
          Logged by the training library: tracked changes against each repo's commit only. Untracked files and other
          repos are missing, so this code cannot be rebuilt exactly.
        </div>
      ) : (
        <div className="code-note">
          Rebuild it with <code>code-snapshot restore {code.dir} &lt;new folder&gt;</code>
        </div>
      )}
      {code.repos.map((repo) => (
        <RepoView key={repo.path} repo={repo} />
      ))}
    </>
  );
}

function RepoView({ repo }: { repo: RepoCode }) {
  const at = repo.base === repo.head ? `at ${short(repo.head)}` : `${short(repo.base)} → HEAD ${short(repo.head)}`;
  return (
    <section className="code-repo" aria-label={`repo ${repo.path}`}>
      <h6>
        <span className="code-repo-path">{repo.path === "." ? "root" : repo.path}</span>
        {repo.branch && <span className="code-repo-meta">{repo.branch}</span>}
        <span className="code-repo-meta" title={repo.base_ref ? `base: merge base with ${repo.base_ref}` : undefined}>
          {at}
        </span>
        <span className="code-repo-meta">
          {repo.files.length === 0 ? "no changes" : `${repo.files.length} file${repo.files.length === 1 ? "" : "s"} changed`}
        </span>
      </h6>
      {repo.remote && <div className="code-repo-remote">{repo.remote}</div>}
      {repo.files.map((file) => (
        <FileView key={file.path} file={file} />
      ))}
    </section>
  );
}

/** A changed file; its diff is rendered only while open, since a patch can be large. */
function FileView({ file }: { file: FileDiff }) {
  const [open, setOpen] = useState(false);
  return (
    <details className="code-file" onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>{file.path}</summary>
      {open && (
        <pre className="code-diff">
          {file.diff.split("\n").map((line, i) => (
            <span key={i} className={lineClass(line)}>
              {line}
              {"\n"}
            </span>
          ))}
        </pre>
      )}
    </details>
  );
}

function lineClass(line: string): string | undefined {
  if (line.startsWith("+++") || line.startsWith("---")) return "diff-file";
  if (line.startsWith("+")) return "diff-add";
  if (line.startsWith("-")) return "diff-del";
  if (line.startsWith("@@")) return "diff-hunk";
  return undefined;
}
