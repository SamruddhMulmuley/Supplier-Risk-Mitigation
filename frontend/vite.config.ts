import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// API_URL lets the end-to-end tests point a second dev server at their own API.
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { "/api": process.env.API_URL ?? "http://127.0.0.1:8000" } },
});
