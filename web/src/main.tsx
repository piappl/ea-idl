import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { ApiError, onReadOnlyRefusal } from "./api/client";
import { announceRole, watchRole } from "./api/role";
import "./theme.css";
import { startTheme } from "./theme";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // a 4xx will not change on retry
      retry: (count, error) =>
        !(error instanceof ApiError && error.status >= 400 && error.status < 500) && count < 3,
      refetchOnWindowFocus: false,
    },
  },
});

// The page asks its role again when it may have changed: a write refused as a reviewer's, another tab of this
// browser loaded with a token (the review link demotes this tab), or this tab shown again.
const askRole = () => queryClient.invalidateQueries({ queryKey: ["me"] });
onReadOnlyRefusal(askRole);
watchRole(askRole);

// The token has become a cookie with the page's response: keep it out of the address bar and history, and tell
// the browser's other tabs, whose role it may have changed.
const here = new URL(window.location.href);
if (here.searchParams.has("token")) {
  here.searchParams.delete("token");
  window.history.replaceState(window.history.state, "", here);
  announceRole();
}

startTheme();

const root = document.getElementById("root");
if (root) {
  createRoot(root).render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        <App />
      </QueryClientProvider>
    </StrictMode>,
  );
}
