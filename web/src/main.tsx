import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { getModels } from "./api/client";

const queryClient = new QueryClient();

function Models() {
  const { data, error } = useQuery({ queryKey: ["models"], queryFn: getModels });
  if (error) return <p>{String(error)}</p>;
  if (!data) return <p>Loading...</p>;
  return (
    <ul>
      {data.map((m) => (
        <li key={m.name}>{m.name}</li>
      ))}
    </ul>
  );
}

const root = document.getElementById("root");
if (root) {
  createRoot(root).render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        <Models />
      </QueryClientProvider>
    </StrictMode>,
  );
}
