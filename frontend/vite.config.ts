import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development, calls to /health and /api go to the backend on port 8000,
// so the browser sees one address and there are no CORS problems.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/health": "http://localhost:8000",
      "/api": "http://localhost:8000",
    },
  },
});
