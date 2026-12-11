import { render, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ReplyText } from "./ReplyText";

// Stands in for the real mermaid; it is only loaded when a reply has a diagram.
const mermaid = vi.hoisted(() => ({
  initialize: vi.fn(),
  render: vi.fn(async (id: string) => ({
    svg: `<svg xmlns="http://www.w3.org/2000/svg" id="${id}"><style>#${id} rect{fill:#fff}</style><rect width="10" height="10"/><text>Start</text></svg>`,
  })),
}));
vi.mock("mermaid", () => ({ default: mermaid }));

const F = "```";

describe("ReplyText", () => {
  it("shows light Markdown as formatting and drops relative links", () => {
    const { container } = render(<ReplyText text={"**Hi**\n- one\n- [MSSP](../mssp.html)"} />);
    expect(container.querySelector("strong")?.textContent).toBe("Hi");
    expect(container.querySelectorAll("li")).toHaveLength(2);
    expect(container.querySelector("a")).toBeNull();
    expect(container.textContent).not.toContain("**");
  });

  it("draws a diagram like the widget, with the source behind View as text", async () => {
    const { container } = render(<ReplyText text={`Steps:\n${F}mermaid\nflowchart LR\n  A[Start] --> B[End]\n${F}\nDone.`} />);
    await waitFor(() => expect(container.querySelector(".scb-diagram")?.getAttribute("data-state")).toBe("ready"));
    expect(mermaid.initialize).toHaveBeenCalledWith(expect.objectContaining({ securityLevel: "strict", htmlLabels: false }));
    expect(container.querySelector(".scb-diagram-view svg rect")).not.toBeNull();
    expect(container.querySelector("summary")?.textContent).toBe("View as text");
    expect(container.textContent).toContain("Done.");
  });

  it("keeps hostile text and refused diagrams as text", async () => {
    mermaid.render.mockClear();
    const evil = '<img src=x onerror="alert(1)">';
    const { container } = render(<ReplyText text={`${evil}\n${F}mermaid\nflowchart LR\n  click A "javascript:alert(1)"\n${F}`} />);
    await new Promise((r) => setTimeout(r, 0));
    expect(container.querySelector("img, script, svg")).toBeNull();
    expect(container.textContent).toContain(evil);
    expect(container.querySelector(".scb-diagram")?.getAttribute("data-state")).toBe("text");
    expect(mermaid.render).not.toHaveBeenCalled();
  });

  it("shows plain replies unchanged", () => {
    const { container } = render(<ReplyText text="The answer is 42." />);
    expect(container.textContent).toBe("The answer is 42.");
  });
});
