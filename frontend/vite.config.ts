/// <reference types="vitest/config" />
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { "@": new URL("./src", import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1") },
  },
  server: {
    port: 5173,
    // Tenants are served at <slug>.localhost and the platform console at admin.localhost;
    // browsers resolve *.localhost to the loopback address without hosts-file changes.
    allowedHosts: [".localhost"],
    // Same-origin API calls in development, so the refresh cookie works as in production.
    proxy: { "/api": { target: process.env.VITE_API_PROXY ?? "http://localhost:8000", changeOrigin: false } },
  },
  preview: {
    port: 4173,
    allowedHosts: [".localhost"],
    proxy: { "/api": { target: process.env.VITE_API_PROXY ?? "http://localhost:8000", changeOrigin: false } },
  },
  build: { chunkSizeWarningLimit: 600 },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    css: false,
    // The first test in a file also pays for transforming its imports on a cold cache.
    testTimeout: 15_000,
  },
});
