import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  // Widget code imported from ../widget (the bot preview, reply diagrams) resolves
  // mermaid from the dashboard's own node_modules; the image copies no widget node_modules.
  resolve: { dedupe: ["mermaid"] },
  server: {
    // Same shape as nginx: /api/x on the dashboard becomes /x on the admin API.
    proxy: { "/api": { target: "http://127.0.0.1:8081", rewrite: (p) => p.replace(/^\/api/, "") } },
    // The bot editor's live preview runs the chat widget's own source (src/lib/widgetStage.ts).
    fs: { allow: [".", "../widget/src/widget"] },
  },
  build: { outDir: "dist", sourcemap: false },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    css: false,
    testTimeout: 30000,
  },
});
