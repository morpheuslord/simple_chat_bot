import { defineConfig } from "vite";

// The chat UI that runs inside the iframe page. It is an ES module so the
// diagram renderer (mermaid) can stay in separate chunks that load only when
// a reply holds a diagram. Everything lands flat in dist/widget/, because the
// API serves /static/widget/<name>.js from one folder and nothing deeper.
export default defineConfig({
  // Chunk imports resolve against widget.js itself, wherever it is served.
  base: "./",
  build: {
    outDir: "dist/widget",
    emptyOutDir: true,
    target: "es2020",
    cssCodeSplit: false,
    modulePreload: false,
    // mermaid's chunks are big but only load for the first diagram.
    chunkSizeWarningLimit: 2000,
    rollupOptions: {
      input: "src/widget/index.ts",
      output: {
        format: "es",
        entryFileNames: "widget.js",
        // Hash-only names match the API's static file pattern ([A-Za-z0-9_-]).
        chunkFileNames: "chunk-[hash].js",
        assetFileNames: "widget[extname]",
      },
    },
  },
});
