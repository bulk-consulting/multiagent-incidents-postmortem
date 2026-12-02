import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Vite is the tool that serves the React app while we develop (port 5173, the one the API allows in CORS).
export default defineConfig({
  plugins: [react()],
  server: { port: 5173 },
});
