import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    environment: "jsdom",
    include: ["tests/**/*.test.ts"],
    restoreMocks: true,
    // Lets tests read the real stylesheet, e.g. to check its defaults.
    css: { include: [/widget\.css/] },
  },
});
