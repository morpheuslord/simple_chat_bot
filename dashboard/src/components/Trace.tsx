import type { KImage, PassageVia, ReplyLabel, RunResult, StageUsage } from "../api/types";
import { Format } from "../lib/format";
import { Badge, type Tone } from "./ui";
import { ReplyText } from "./ReplyText";

export function labelTone(label: ReplyLabel | null | undefined): Tone {
  switch (label) {
    case "answered":
    case "pleasantry":
      return "ok";
    case "not_in_knowledge":
    case "unavailable":
      return "warn";
    case "off_topic":
    case "sensitive":
    case "injection":
    case "abusive":
      return "bad";
    default:
      return "";
  }
}

/** The reply label; with a request's `details`, also says when the answer came from the cache. */
export function LabelBadge({ label, details }: { label: ReplyLabel | null | undefined; details?: Record<string, unknown> }) {
  if (!label) return <span className="muted">{Format.dash}</span>;
  const cached = details?.cache_hit === true;
  const match = typeof details?.cache_match === "string" ? details.cache_match : "";
  return (
    <>
      <Badge tone={labelTone(label)}>{label}</Badge>
      {cached && <> <Badge tone="info">{match ? `cached (${match})` : "cached"}</Badge></>}
    </>
  );
}

const VIA_LABEL: Record<PassageVia, string> = {
  search: "search",
  section: "search + section",
  entity: "graph: entity",
  link: "graph: link",
};

/** Why a retrieved passage is there; graph additions also say what matched. */
export function ViaBadge({ via = "search", matched = [] }: { via?: PassageVia; matched?: string[] }) {
  const label = VIA_LABEL[via] ?? via;
  const what = matched.length > 0 ? ` (${Format.truncate(matched.join(", "), 60)})` : "";
  return <Badge tone={via === "search" ? "" : "info"}>{label + what}</Badge>;
}

/** Per-stage usage with a totals row. Totals come from the server when given, else are summed here. */
export function UsageTable({ stages, totals }: { stages: StageUsage[]; totals?: { input_tokens: number; output_tokens: number; cost_usd: string; latency_ms: number } }) {
  if (stages.length === 0) return <div className="muted">No model calls (answered without a model).</div>;
  const sum = (f: (s: StageUsage) => number) => stages.reduce((a, s) => a + f(s), 0);
  const total = totals ?? {
    input_tokens: sum((s) => s.input_tokens),
    output_tokens: sum((s) => s.output_tokens),
    cost_usd: String(sum((s) => Number(s.cost_usd))),
    latency_ms: sum((s) => s.latency_ms),
  };
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Stage</th>
            <th>Model</th>
            <th className="num">In</th>
            <th className="num">Out</th>
            <th className="num">Cache read</th>
            <th className="num">Cache write</th>
            <th className="num">Requests</th>
            <th className="num">Tools</th>
            <th className="num">Latency</th>
            <th className="num">Cost</th>
          </tr>
        </thead>
        <tbody>
          {stages.map((s, i) => (
            <tr key={`${s.stage}-${i}`}>
              <td>{s.stage}</td>
              <td>
                <span className="mono">{s.model_name}</span> <span className="hint">{s.provider_kind}</span>
              </td>
              <td className="num">{Format.int(s.input_tokens)}</td>
              <td className="num">{Format.int(s.output_tokens)}</td>
              <td className="num">{Format.int(s.cache_read_tokens)}</td>
              <td className="num">{Format.int(s.cache_write_tokens)}</td>
              <td className="num">{s.model_requests}</td>
              <td className="num">{s.tool_calls}</td>
              <td className="num">{Format.ms(s.latency_ms)}</td>
              <td className="num">{Format.usd(s.cost_usd)}</td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr>
            <th colSpan={2}>Total</th>
            <th className="num">{Format.int(total.input_tokens)}</th>
            <th className="num">{Format.int(total.output_tokens)}</th>
            <th className="num">{Format.int(sum((s) => s.cache_read_tokens))}</th>
            <th className="num">{Format.int(sum((s) => s.cache_write_tokens))}</th>
            <th className="num">{sum((s) => s.model_requests)}</th>
            <th className="num">{sum((s) => s.tool_calls)}</th>
            <th className="num">{Format.ms(total.latency_ms)}</th>
            <th className="num">{Format.usd(total.cost_usd)}</th>
          </tr>
        </tfoot>
      </table>
    </div>
  );
}

export function ImageStrip({ images, imageUrl }: { images: KImage[]; imageUrl: (id: string) => string }) {
  if (images.length === 0) return null;
  return (
    <div className="row">
      {images.map((img) => (
        <figure key={img.id} className="thumb-figure">
          <img className="thumb" src={imageUrl(img.id)} alt={img.caption ?? "Knowledge image"} loading="lazy" />
          {img.caption && <figcaption className="hint">{Format.truncate(img.caption, 40)}</figcaption>}
        </figure>
      ))}
    </div>
  );
}

/** Full trace of one pipeline run: reply, label, searches, citations, checks, per-stage usage. */
export function TraceView({ result, imageUrl }: { result: RunResult; imageUrl: (id: string) => string }) {
  const cited = new Set(result.cited_chunk_ids);
  return (
    <div className="stack" data-testid="trace">
      <div className="row">
        <LabelBadge label={result.label} />
        {result.language && <Badge>{`language: ${result.language}`}</Badge>}
        <Badge tone={result.checks.grounding === "passed" ? "ok" : result.checks.grounding === "failed" ? "bad" : ""}>{`grounding: ${result.checks.grounding}`}</Badge>
        {result.checks.judge_verdict && <Badge tone="info">{`judge: ${result.checks.judge_verdict}`}</Badge>}
      </div>
      <div>
        <h3>Reply</h3>
        <ReplyText text={result.reply} />
      </div>
      <ImageStrip images={result.images} imageUrl={imageUrl} />
      <div>
        <h3>Searches ({result.searches.length})</h3>
        {result.searches.length === 0 && <div className="muted">The agent made no searches.</div>}
        {result.searches.map((s, i) => (
          <div key={i} className="trace-stage">
            <div className="trace-query">
              <span className="muted">Query</span> <strong>{s.query}</strong>
            </div>
            {s.passages.length === 0 && <div className="muted">No passages returned.</div>}
            {s.passages.map((p) => (
              <div key={p.chunk_id} className={`passage ${cited.has(p.chunk_id) ? "cited" : ""}`}>
                <div className="hint">
                  score {p.score.toFixed(3)} <ViaBadge via={p.via} matched={p.matched} /> {cited.has(p.chunk_id) && <Badge tone="ok">cited</Badge>}
                </div>
                <div>{Format.truncate(p.text, 400)}</div>
              </div>
            ))}
          </div>
        ))}
      </div>
      <div>
        <h3>Usage per stage</h3>
        <UsageTable
          stages={result.stages}
          totals={{ input_tokens: result.totals.input_tokens, output_tokens: result.totals.output_tokens, cost_usd: result.totals.cost_usd, latency_ms: result.totals.latency_ms }}
        />
      </div>
    </div>
  );
}
