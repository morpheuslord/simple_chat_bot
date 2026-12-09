import { defineConfig } from "vite";

// The loader is a tiny dependency-free IIFE that leaves no globals behind.
export default defineConfig({
  build: {
    outDir: "dist",
    emptyOutDir: true,
    target: "es2019",
    rollupOptions: {
      input: "src/loader/index.ts",
      output: { format: "iife", entryFileNames: "loader.js" },
    },
  },
});
