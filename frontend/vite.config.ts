/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The dev server proxies API + WebSocket traffic to FastAPI, so the browser sees one origin (no CORS).
const API = process.env.MARICO_API ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/calls": { target: API, ws: true, changeOrigin: false },
      "/retailers": API,
      "/health": API,
    },
  },
  test: { environment: "jsdom", include: ["src/**/*.test.ts"] },
});
