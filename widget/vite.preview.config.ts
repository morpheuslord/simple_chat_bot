import { defineConfig } from "vite";

// Local design preview. `npm run preview` serves dev/preview.html with live
// reload; `npm run build:preview` writes dev/build/preview.js so that
// dev/preview-static.html opens straight from disk with no server.
export default defineConfig({
  server: { open: "/dev/preview.html" },
  build: {
    outDir: "dev/build",
    emptyOutDir: true,
    target: "es2020",
    rollupOptions: {
      input: "dev/preview.ts",
      output: { format: "iife", entryFileNames: "preview.js" },
    },
  },
});
