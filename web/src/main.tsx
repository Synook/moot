import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import "./styles/global.css";

async function start() {
  // Install the in-browser mock server for `npm run dev:mock` (excluded from production builds).
  if (import.meta.env.MODE === "mock") {
    const { installMock } = await import("./mock/server");
    installMock();
  }
  createRoot(document.getElementById("root")!).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
}

void start();
