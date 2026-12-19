/// <reference types="vitest/config" />
import { fileURLToPath } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// `make dev`: Vite serves the UI with hot reload and proxies /api to FastAPI (ADR-0005).
const DEV_PORT = Number(process.env.QBOT_DEV_PORT ?? 5173);
const DEV_API_PORT = Number(process.env.QBOT_DEV_API_PORT ?? 3101);

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
  server: {
    host: "127.0.0.1",
    port: DEV_PORT,
    strictPort: true,
    proxy: { "/api": `http://127.0.0.1:${DEV_API_PORT}` },
  },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}"],
    setupFiles: ["src/test-setup.ts"],
  },
});
