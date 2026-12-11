import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { RunResult, StageUsage } from "../api/types";
import { LabelBadge, TraceView, UsageTable, ViaBadge } from "./Trace";

const stage = (over: Partial<StageUsage> = {}): StageUsage => ({
  stage: "answer", provider_kind: "openai", model_name: "gpt-x", input_tokens: 1200, output_tokens: 150,
  cache_read_tokens: 0, cache_write_tokens: 0, model_requests: 2, tool_calls: 1, cost_usd: "0.001500", latency_ms: 1800, is_test: true, ...over,
});

const result = (over: Partial<RunResult> = {}): RunResult => ({
  reply: "The answer is 42.", label: "answered", language: "en", images: [],
  searches: [{ query: "meaning of life", passages: [{ chunk_id: "c1", score: 0.91234, text: "Forty-two." }, { chunk_id: "c2", score: 0.5, text: "Other." }] }],
  cited_chunk_ids: ["c1"],
  checks: { grounding: "passed", judge_verdict: null },
  stages: [stage(), stage({ stage: "judge", model_name: "mini", input_tokens: 300, output_tokens: 20, cost_usd: "0.000100", latency_ms: 400, model_requests: 1, tool_calls: 0 })],
  totals: { input_tokens: 1500, output_tokens: 170, cache_read_tokens: 0, model_requests: 3, tool_calls: 1, latency_ms: 2200, cost_usd: "0.001600" },
  ...over,
});
const img = (id: string) => `/img/${id}`;

describe("TraceView", () => {
  it("shows reply, label, searches, citations, stages and totals", () => {
    render(<TraceView result={result()} imageUrl={img} />);
    expect(screen.getByText("The answer is 42.")).toBeInTheDocument();
    expect(screen.getByText("answered")).toBeInTheDocument();
    expect(screen.getByText("meaning of life")).toBeInTheDocument();
    expect(screen.getByText("0.912", { exact: false })).toBeInTheDocument();
    expect(screen.getAllByText("cited")).toHaveLength(1);
    expect(screen.getByText("grounding: passed")).toBeInTheDocument();
    const rows = screen.getAllByRole("row");
    expect(rows).toHaveLength(1 + 2 + 1);
    const footer = within(rows[rows.length - 1]!);
    expect(footer.getByText("$0.001600")).toBeInTheDocument();
    expect(footer.getByText("2.20 s")).toBeInTheDocument();
  });

  it("handles a run with no searches and no model calls", () => {
    render(<TraceView result={result({ searches: [], stages: [], label: "pleasantry", language: null })} imageUrl={img} />);
    expect(screen.getByText("The agent made no searches.")).toBeInTheDocument();
    expect(screen.getByText(/No model calls/)).toBeInTheDocument();
  });

  it("renders hostile text as text, never as markup", () => {
    const evil = '<img src=x onerror="alert(1)"><script>alert(2)</script>';
    const { container } = render(
      <TraceView
        result={result({
          reply: evil,
          searches: [{ query: evil, passages: [{ chunk_id: "c1", score: 1, text: evil }] }],
          checks: { grounding: "failed", judge_verdict: evil },
          images: [{ id: "i1", source_id: "s", url: "javascript:alert(1)", caption: evil, ocr_text: evil, location: {}, state: "approved", screen_reasons: [] }],
        })}
        imageUrl={img}
      />,
    );
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelectorAll("img[onerror]")).toHaveLength(0);
    expect(container.querySelector("img")?.getAttribute("src")).toBe("/img/i1");
    expect(screen.getAllByText(evil, { exact: false }).length).toBeGreaterThan(0);
  });

  it("copes with absurd numbers", () => {
    render(<UsageTable stages={[stage({ input_tokens: 9e15, cost_usd: "not-a-number", latency_ms: -5 })]} />);
    expect(screen.getAllByText("—").length).toBeGreaterThan(0);
  });
});

describe("LabelBadge", () => {
  it("marks answers served from the cache, with the match kind", () => {
    render(<LabelBadge label="answered" details={{ cache_hit: true, cache_match: "semantic" }} />);
    expect(screen.getByText("answered")).toBeInTheDocument();
    expect(screen.getByText("cached (semantic)")).toBeInTheDocument();
  });

  it("shows no cache badge for model answers or odd details", () => {
    for (const details of [undefined, {}, { cache_hit: "true" }, { cache_hit: false, cache_match: "exact" }]) {
      const { unmount } = render(<LabelBadge label="answered" details={details} />);
      expect(screen.queryByText(/cached/)).toBeNull();
      unmount();
    }
  });
});

describe("ViaBadge", () => {
  it("says why a passage is there, defaulting to search for old traces", () => {
    render(<TraceView result={result({ searches: [{ query: "q", passages: [
      { chunk_id: "c1", score: 0.5, text: "Hit." },
      { chunk_id: "c2", score: 0, text: "Added.", via: "entity", matched: ["Acme Shield"] },
      { chunk_id: "c3", score: 0, text: "Linked.", via: "link", matched: ["Managed detection"] },
    ] }] })} imageUrl={img} />);
    expect(screen.getByText("search")).toBeInTheDocument();
    expect(screen.getByText("graph: entity (Acme Shield)")).toBeInTheDocument();
    expect(screen.getByText("graph: link (Managed detection)")).toBeInTheDocument();
  });

  it("keeps long or hostile matches short and as text", () => {
    const evil = "<b>x</b>".repeat(40);
    const { container } = render(<ViaBadge via="section" matched={[evil]} />);
    expect(container.querySelector("b")).toBeNull();
    expect(container.textContent!.length).toBeLessThan(100);
    expect(container.textContent).toContain("search + section");
  });
});
