import { defineConfig } from "vite";

// The chat UI that runs inside the iframe page.
export default defineConfig({
  build: {
    outDir: "dist",
    emptyOutDir: false,
    target: "es2020",
    cssCodeSplit: false,
    rollupOptions: {
      input: "src/widget/index.ts",
      output: {
        format: "iife",
        entryFileNames: "widget.js",
        assetFileNames: "widget[extname]",
      },
    },
  },
});
