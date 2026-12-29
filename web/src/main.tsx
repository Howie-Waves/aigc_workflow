import { MutationCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router";
import { App } from "./App";
import { notify } from "./ui/notice";
import "./styles/base.css";
import "./styles/home.css";
import "./styles/project.css";

const store = new QueryClient({
  defaultOptions: { queries: { retry: 1 } },
  mutationCache: new MutationCache({ onError: (e) => notify(e.message) }), // 按钮点下去出了错，统一在上面说
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={store}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
