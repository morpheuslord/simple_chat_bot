import "@testing-library/jest-dom/vitest";
import { cleanup, configure } from "@testing-library/react";
import { afterEach } from "vitest";

// Lazy page chunks are transformed on first use, which can be slow on a cold run.
configure({ asyncUtilTimeout: 10000 });
afterEach(() => cleanup());
