import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { ApiError, onReadOnlyRefusal } from "./api/client";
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

// A write refused as a reviewer's: the browser opened the review link since; the page asks its role again.
onReadOnlyRefusal(() => queryClient.invalidateQueries({ queryKey: ["me"] }));

// The token has become a cookie with the page's response: keep it out of the address bar and history.
const here = new URL(window.location.href);
if (here.searchParams.has("token")) {
  here.searchParams.delete("token");
  window.history.replaceState(window.history.state, "", here);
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
