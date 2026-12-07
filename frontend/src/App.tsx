import { useState, useSyncExternalStore } from "react";
import { Link, NavLink, Route, Routes, useLocation } from "react-router-dom";
import { isAccessLinkNeeded, subscribeAccessLinkNeeded } from "./api/client";
import { useDescriptionsWatch, useServerInfo } from "./api/hooks";
import { useCapabilities } from "./api/useCapabilities";
import { AccessLinkNeeded } from "./components/AccessLinkNeeded";
import { ChatButton } from "./components/ChatButton";
import { ChatPanel } from "./components/ChatPanel";
import { PageMessage } from "./components/PageMessage";
import { PlayStatus } from "./components/PlayStatus";
import { RenderProgress } from "./components/RenderProgress";
import { ServerStatusButton } from "./components/ServerStatus";
import { SyncStatus } from "./components/SyncStatus";
import { storedChatOpen } from "./lib/chatPanelState";
import { projectNotesUrl } from "./lib/format";
import { runsHomeUrl } from "./lib/lastRunsView";
import { ClusterPage } from "./pages/ClusterPage";
import { ComparePage } from "./pages/ComparePage";
import { DeletedRunsPage } from "./pages/DeletedRunsPage";
import { NotesPage } from "./pages/NotesPage";
import { RenderFixesPage } from "./pages/RenderFixesPage";
import { RunPage } from "./pages/RunPage";
import { RunsPage } from "./pages/RunsPage";
import "./App.css";

/** The title: back to the runs table as it was last shown; on the table itself, to all runs. */
function TitleLink() {
  const onTable = useLocation().pathname === "/"; // and re-rendered on every navigation
  return (
    <Link to={onTable ? "/" : runsHomeUrl()} className="app-title">
      Experiments
    </Link>
  );
}

/** The link to the Cluster page, named after the source when there is one; none without cluster
 * sources. */
function ClusterLink() {
  const sources = useServerInfo().data?.cluster_sources ?? [];
  if (sources.length === 0) return null;
  return (
    <NavLink to="/cluster" className="app-nav-link">
      {sources.length === 1 ? sources[0] : "Clusters"}
    </NavLink>
  );
}

/** The link to the Notes page: the notes of the project shown on the runs table, if one is. */
function NotesLink() {
  const location = useLocation();
  const project =
    location.pathname === "/"
      ? new URLSearchParams(location.search).get("experiment")
      : null;
  return (
    <NavLink
      to={project ? projectNotesUrl(project) : "/notes"}
      className="app-nav-link"
      title="Notes per project"
    >
      Notes
    </NavLink>
  );
}

/** The link to Claude's fixes of failed renders; only with `[render.fix]` in config.toml. */
function RenderFixesLink() {
  const caps = useCapabilities();
  if (!caps.features.render_fix) return null;
  return (
    <NavLink to="/render-fixes" className="app-nav-link" title="Renders that failed repeatedly, investigated by Claude">
      Render fixes
    </NavLink>
  );
}

/** Refetches the runs and summaries when Claude has written descriptions, on every page. Its own
 * component, so that the status answers re-render nothing else. */
function DescriptionsWatch() {
  useDescriptionsWatch();
  return null;
}

/** Routes: `/` runs table, `/run?id=` run page, `/compare?ids=` compare view, `/deleted` the
 * deleted runs, `/cluster` the cluster queue, `/notes?experiment=` a project's notes, `/render-fixes`
 * Claude's fixes of failed renders. Under the header, on every page: the line of a policy playing in the lab.
 * After a 401 from the API, only the page that says how to get in. */
export function App() {
  const accessLinkNeeded = useSyncExternalStore(subscribeAccessLinkNeeded, isAccessLinkNeeded);
  const chatOn = useCapabilities().features.chat;
  const [chatOpen, setChatOpen] = useState(storedChatOpen.get);
  const toggleChat = () => {
    storedChatOpen.set(!chatOpen);
    setChatOpen(!chatOpen);
  };
  if (accessLinkNeeded) return <AccessLinkNeeded />;
  return (
    <div className="app">
      <header className="app-header">
        <TitleLink />
        <NotesLink />
        <ClusterLink />
        <RenderFixesLink />
        <SyncStatus />
        <RenderProgress />
        <ServerStatusButton />
        <DescriptionsWatch />
        <ChatButton open={chatOpen} onToggle={toggleChat} />
      </header>
      <PlayStatus />
      <div className="app-body">
        <main className="app-main">
          <Routes>
            <Route path="/" element={<RunsPage />} />
            <Route path="/run" element={<RunPage />} />
            <Route path="/compare" element={<ComparePage />} />
            <Route path="/deleted" element={<DeletedRunsPage />} />
            <Route path="/cluster" element={<ClusterPage />} />
            <Route path="/notes" element={<NotesPage />} />
            <Route path="/render-fixes" element={<RenderFixesPage />} />
            <Route
              path="*"
              element={<PageMessage>No such page.</PageMessage>}
            />
          </Routes>
        </main>
        {chatOn && chatOpen && <ChatPanel onClose={toggleChat} />}
      </div>
    </div>
  );
}
