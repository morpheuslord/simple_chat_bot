import { describe, expect, it } from "vitest";
import { REPLY_LABELS } from "../api/types";
import { LABEL_COLORS, LABEL_NAMES, seriesName } from "./Chart";

describe("Chart labels", () => {
  it("gives every reply label a plain name and a fixed colour", () => {
    for (const label of REPLY_LABELS) {
      expect(LABEL_NAMES[label]).toMatch(/^[A-Z][a-z ]+$/);
      expect(LABEL_COLORS[label]).toMatch(/^#[0-9a-f]{6}$/i);
    }
  });

  it("names reply labels plainly and leaves other series names alone", () => {
    expect(seriesName("not_in_knowledge")).toBe("Not in knowledge");
    expect(seriesName("Verifications")).toBe("Verifications");
    expect(seriesName("toString")).toBe("toString");
  });
});
