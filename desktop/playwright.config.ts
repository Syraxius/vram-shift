import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./tests",
  outputDir: "../build/ui-results",
  webServer: {
    command: "npx vite preview --host 127.0.0.1 --port 4317 --strictPort",
    url: "http://127.0.0.1:4317",
  },
  use: {
    baseURL: "http://127.0.0.1:4317",
    viewport: { width: 940, height: 654 },
  },
});
