import { createRoot } from "react-dom/client";
import App from "./App.tsx";
// Fonts are bundled with the app (no external font CDN)
import "@fontsource-variable/inter";
import "@fontsource-variable/space-grotesk";
import "./index.css";
import { initializeAuth } from "./lib/auth/msal";

initializeAuth()
  .catch((error) => console.error("Failed to initialize sign-in", error))
  .finally(() => createRoot(document.getElementById("root")!).render(<App />));
