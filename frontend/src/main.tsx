import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./assistant/callback";
import "./design/fonts";
import "./design/okx-theme.css";
import "./design/tokens.css";
import "./design/islands.css";
import "./design/themes.css";
import { startTheme } from "./design/theme";
import App from "./App";

startTheme();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
