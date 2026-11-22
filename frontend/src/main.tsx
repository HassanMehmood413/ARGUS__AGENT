import "./index.css";

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";

import { App } from "./App";
import { IncidentsProvider } from "./state/IncidentsProvider";

const root = document.getElementById("root");
if (root === null) {
  throw new Error("index.html has no #root element");
}

createRoot(root).render(
  <StrictMode>
    <BrowserRouter>
      <IncidentsProvider>
        <App />
      </IncidentsProvider>
    </BrowserRouter>
  </StrictMode>,
);
