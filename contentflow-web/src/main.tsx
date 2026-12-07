import { createRoot } from "react-dom/client";
import App from "./App.tsx";
import "./index.css";
import { initializeAuth } from "./lib/auth/msal";

initializeAuth()
  .catch((error) => console.error("Failed to initialize sign-in", error))
  .finally(() => createRoot(document.getElementById("root")!).render(<App />));
