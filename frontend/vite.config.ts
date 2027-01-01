import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: { host: "localhost", port: 5173, strictPort: true },
  test: { environment: "jsdom", globals: true, testTimeout: 20_000, setupFiles: ["./src/test/setup.ts"], exclude: ["node_modules", "dist", "e2e"] },
});
