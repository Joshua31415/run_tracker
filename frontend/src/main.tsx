import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
// Imported before App so that component styles come after the shared ones.
import "./theme.css";
import { QUERY_DEFAULTS } from "./api/hooks";
import { App } from "./App";

// Run data changes only when a sync, index build, render or describing finishes (see api/hooks.ts),
// so cached data stays fresh until then and is not polled or refetched on window focus. The sync,
// render, play and describe statuses are the exceptions: they set their own polling.
const queryClient = new QueryClient({ defaultOptions: { queries: QUERY_DEFAULTS } });

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
