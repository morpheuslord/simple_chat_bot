import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { Chunk, ItemState, KImage, PreviewPassage, ReviewItem, Source, SourceStatus } from "../api/types";
import { useApi, useAuth, usePagedList } from "../app/context";
import { ReadOnlyNote } from "../components/access";
import { BotSelect } from "../components/pickers";
import { ViaBadge } from "../components/Trace";
import { Badge, Banner, Card, CheckField, ConfirmButton, Empty, ErrorNote, LoadMore, Loading, PageHead, SelectField, Tabs, TextField, type Tone } from "../components/ui";
import { BotForm } from "../lib/botForm";
import { Format } from "../lib/format";
import { ITEM_STATE, SOURCE_KIND, SOURCE_STATUS, sentence } from "./copy";
import "../styles/pages.css";

type Tab = "sources" | "chunks" | "images" | "review" | "test";
const IN_PROGRESS: SourceStatus[] = ["queued", "converting", "ocr", "screening", "embedding"];
const FILE_ACCEPT = ".pdf,.docx,.pptx,.xlsx,.csv,.txt,.md,.html,.png,.jpg,.jpeg,.webp,.tif,.tiff";
const MAX_FILE_BYTES = 1024 * 1024 * 1024; // matches the API's 1 GB knowledge cap

export function sourceTone(s: SourceStatus): Tone {
  if (s === "ready") return "ok";
  if (s === "failed") return "bad";
  if (s === "needs_review") return "warn";
  return "info";
}
const stateTone = (s: ItemState): Tone => (s === "approved" ? "ok" : s === "held" ? "warn" : "bad");

export function KnowledgePage() {
  const [botId, setBotId] = useState("");
  const [tab, setTab] = useState<Tab>("sources");
  const { can } = useAuth();
  return (
    <>
      <PageHead title="Knowledge" subtitle="The files and web pages each bot answers from, and what you have approved or held back.">
        <BotSelect value={botId} onChange={setBotId} />
      </PageHead>
      {!can("knowledge", "edit") && <ReadOnlyNote area="knowledge" />}
      {!botId ? (
        <Empty>{can("bots", "view") ? "Choose a bot above to see and manage what it answers from." : "Choosing a bot needs view access to Bots. Ask an owner for it."}</Empty>
      ) : (
        <>
          <Tabs
            active={tab}
            onChange={setTab}
            tabs={[
              { key: "sources", label: "Sources" },
              { key: "chunks", label: "Passages" },
              { key: "images", label: "Images" },
              { key: "review", label: "Waiting for review" },
              { key: "test", label: "Test a question" },
            ]}
          />
          {tab === "sources" && <SourcesTab botId={botId} />}
          {tab === "chunks" && <ChunksTab botId={botId} />}
          {tab === "images" && <ImagesTab botId={botId} />}
          {tab === "review" && <ReviewTab botId={botId} />}
          {tab === "test" && <RetrievalTab botId={botId} />}
        </>
      )}
    </>
  );
}

function SourcesTab({ botId }: { botId: string }) {
  const api = useApi();
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["sources", botId],
    queryFn: () => api.sources(botId, { limit: 200 }),
    refetchInterval: (query) => (query.state.data?.items.some((s) => IN_PROGRESS.includes(s.status)) ? 4000 : false),
  });
  const refresh = () => qc.invalidateQueries({ queryKey: ["sources", botId] });
  const [fileError, setFileError] = useState<string | null>(null);
  const [sending, setSending] = useState<string | null>(null);
  const upload = useMutation({
    mutationFn: async (files: File[]) => {
      if (files.length < 1 || files.length > 10) throw new Error("Choose between 1 and 10 files at a time.");
      const big = files.find((f) => f.size > MAX_FILE_BYTES);
      if (big) throw new Error(`${big.name} is larger than 1 GB. Split it or shrink it, then try again.`);
      {
        const empty = files.find((f) => f.size === 0);
        if (empty) throw new Error(`${empty.name} is empty. Choose a file with content.`);
      }
      return api.uploadFiles(botId, files, (i, f) =>
        setSending(files.length > 1 ? `Uploading ${i + 1} of ${files.length}: ${f.name}` : `Uploading ${f.name}`),
      );
    },
    onSuccess: () => setFileError(null),
    onError: (e) => setFileError(e instanceof Error && e.name !== "ApiError" ? e.message : null),
    // Files sent before a refusal are already queued, so refresh either way.
    onSettled: () => {
      setSending(null);
      void refresh();
    },
  });

  const [url, setUrl] = useState("");
  const [crawl, setCrawl] = useState(false);
  const [depth, setDepth] = useState("1");
  const [pages, setPages] = useState("50");
  const [sitemap, setSitemap] = useState(false);
  const [recrawl, setRecrawl] = useState("");
  const depthN = Number(depth), pagesN = Number(pages), recrawlN = Number(recrawl);
  const urlOk = BotForm.isHttpUrl(url.trim());
  const crawlOk = !crawl || (Number.isInteger(depthN) && depthN >= 0 && depthN <= 5 && Number.isInteger(pagesN) && pagesN >= 1 && pagesN <= 500 && (recrawl === "" || (Number.isInteger(recrawlN) && recrawlN >= 1 && recrawlN <= 8760)));
  const addUrl = useMutation({
    mutationFn: () =>
      api.addUrl(botId, {
        url: url.trim(),
        ...(crawl ? { crawl: { max_depth: depthN, max_pages: pagesN, use_sitemap: sitemap, recrawl_every_hours: recrawl === "" ? null : recrawlN } } : {}),
      }),
    onSuccess: () => {
      setUrl("");
      void refresh();
    },
  });
  const reingest = useMutation({ mutationFn: (id: string) => api.reingest(id), onSuccess: refresh });
  const remove = useMutation({ mutationFn: (id: string) => api.deleteSource(id), onSuccess: refresh });
  const editable = useAuth().can("knowledge", "edit");

  return (
    <>
      {editable && <div className="grid cols-2">
        <Card title="Upload files">
          <input
            type="file"
            multiple
            accept={FILE_ACCEPT}
            aria-label="Choose files"
            onChange={(e) => {
              const files = Array.from(e.target.files ?? []);
              if (files.length) upload.mutate(files);
              e.target.value = "";
            }}
          />
          <div className="hint">PDF, Word, PowerPoint, Excel, CSV, text, Markdown, HTML or images. Up to 10 files at a time, 1 GB each.</div>
          {fileError && <div className="err" role="alert">{fileError}</div>}
          {upload.isPending && <Loading label={sending ?? "Uploading"} />}
          {!fileError && <ErrorNote error={upload.error} />}
        </Card>
        <Card title="Add a web page">
          <form
            className="stack"
            onSubmit={(e) => {
              e.preventDefault();
              if (urlOk && crawlOk) addUrl.mutate();
            }}
          >
            <TextField label="Page address" value={url} onChange={setUrl} placeholder="https://www.example.com/docs" error={url && !urlOk ? "Enter the full address, starting with https:// or http://." : undefined} />
            <CheckField label="Also follow links from this page" checked={crawl} onChange={setCrawl} hint="Adds the pages it links to, up to the limits below." />
            {crawl && (
              <div className="grid cols-3">
                <TextField label="Links deep (0 to 5)" value={depth} onChange={setDepth} inputMode="numeric" />
                <TextField label="Most pages (1 to 500)" value={pages} onChange={setPages} inputMode="numeric" />
                <TextField label="Crawl again every (hours)" value={recrawl} onChange={setRecrawl} inputMode="numeric" placeholder="Never" />
                <CheckField label="Use the site's sitemap" checked={sitemap} onChange={setSitemap} />
                {!crawlOk && <div className="err">Use whole numbers: 0 to 5 links deep, 1 to 500 pages, and 1 to 8760 hours between crawls.</div>}
              </div>
            )}
            <div>
              <button className="primary" type="submit" disabled={!urlOk || !crawlOk || addUrl.isPending}>
                Add source
              </button>
            </div>
            <ErrorNote error={addUrl.error} />
          </form>
        </Card>
      </div>}
      <Card title="Sources">
        <ErrorNote error={q.error || reingest.error || remove.error} />
        {q.isPending && <Loading label="Loading sources" />}
        {q.data && q.data.items.length === 0 && (
          <Empty>
            {editable
              ? "This bot has nothing to answer from yet. Upload a file or add a web page above; it is ready to use once its status says Ready."
              : "This bot has nothing to answer from yet."}
          </Empty>
        )}
        {q.data && q.data.items.length > 0 && (
          <div className="table-wrap">
            <table className="stack-table">
              <thead>
                <tr>
                  <th>Source</th>
                  <th>Type</th>
                  <th>Status</th>
                  <th className="num">Passages</th>
                  <th className="num">Held</th>
                  <th className="num">Images</th>
                  <th>Last read</th>
                  <th><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {q.data.items.map((s: Source) => (
                  <tr key={s.id}>
                    <td className="cell-text" title={s.origin} data-label="Source">
                      {s.filename ?? s.origin}
                    </td>
                    <td data-label="Type">{SOURCE_KIND[s.kind] ?? sentence(s.kind)}</td>
                    <td data-label="Status">
                      <div className="status-cell">
                        <Badge tone={sourceTone(s.status)}>{SOURCE_STATUS[s.status] ?? sentence(s.status)}</Badge>
                        {s.error && <div className="err">{s.error}</div>}
                        {s.status === "failed" && editable && <span className="hint">Fix the file or page, then read it again.</span>}
                      </div>
                    </td>
                    <td className="num" data-label="Passages">{s.counts.chunks}</td>
                    <td className="num" data-label="Held">{s.counts.held}</td>
                    <td className="num" data-label="Images">{s.counts.images}</td>
                    <td data-label="Last read">{Format.dateTime(s.last_ingested_at)}</td>
                    <td className="cell-action">
                      {editable && <div className="row-actions">
                        <button type="button" className="small" disabled={IN_PROGRESS.includes(s.status) || reingest.isPending} onClick={() => reingest.mutate(s.id)}>
                          Re-ingest
                        </button>
                        <ConfirmButton label="Delete" confirmLabel="Confirm delete" disabled={remove.isPending} onConfirm={() => remove.mutate(s.id)} />
                      </div>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}

function StateFilter({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return (
    <SelectField
      label="State"
      value={value}
      onChange={onChange}
      placeholder="Any state"
      options={(Object.keys(ITEM_STATE) as ItemState[]).map((v) => ({ value: v, label: ITEM_STATE[v] }))}
    />
  );
}

/** Without `onState` (view-only access) the card has no approve/exclude buttons. */
function ChunkCard({ chunk, onState, busy }: { chunk: Chunk; onState?: (s: ItemState) => void; busy: boolean }) {
  return (
    <div className="card item">
      <div className="row between">
        <div className="row">
          <Badge tone={stateTone(chunk.state)}>{ITEM_STATE[chunk.state]}</Badge>
          <span className="hint">Passage {chunk.ordinal}</span>
          {chunk.headings.length > 0 && <span className="hint">{chunk.headings.join(" > ")}</span>}
        </div>
        <div className="row">
          {onState && chunk.state !== "approved" && <button type="button" className="small" disabled={busy} onClick={() => onState("approved")}>Approve</button>}
          {onState && chunk.state !== "excluded" && <button type="button" className="small danger" disabled={busy} onClick={() => onState("excluded")}>Exclude</button>}
        </div>
      </div>
      {chunk.screen_reasons.length > 0 && <div className="row item-flags">{chunk.screen_reasons.map((r, i) => <Badge key={i} tone="warn">{sentence(r)}</Badge>)}</div>}
      <div className="pre-wrap item-text">{Format.truncate(chunk.text, 800)}</div>
    </div>
  );
}

function ChunksTab({ botId }: { botId: string }) {
  const api = useApi();
  const qc = useQueryClient();
  const [state, setState] = useState("");
  const [search, setSearch] = useState("");
  const list = usePagedList<Chunk>(["chunks", botId, state, search], (cursor) => api.chunks(botId, { state, q: search, limit: 50, cursor }));
  const setItem = useMutation({ mutationFn: ({ id, s }: { id: string; s: ItemState }) => api.setItemState("chunk", id, s), onSuccess: () => qc.invalidateQueries({ queryKey: ["chunks", botId] }) });
  const editable = useAuth().can("knowledge", "edit");
  return (
    <>
      <div className="row bottom filter-row table-filters">
        <StateFilter value={state} onChange={setState} />
        <TextField label="Text contains" value={search} onChange={setSearch} maxLength={200} />
      </div>
      <ErrorNote error={list.error || setItem.error} />
      {list.isPending && <Loading label="Loading passages" />}
      {!list.isPending && !list.error && list.items.length === 0 && (
        <Empty action={state || search ? <button type="button" className="small" onClick={() => { setState(""); setSearch(""); }}>Clear filters</button> : undefined}>
          {state || search ? "No passages match these filters." : "No passages yet. They appear once a source has been read. Add one on the Sources tab."}
        </Empty>
      )}
      {list.items.map((c) => (
        <ChunkCard key={c.id} chunk={c} busy={setItem.isPending} onState={editable ? (s) => setItem.mutate({ id: c.id, s }) : undefined} />
      ))}
      <LoadMore hasMore={list.hasMore} loading={list.loadingMore} onClick={list.loadMore} />
    </>
  );
}

function ImageCard({ image, url, onState, busy }: { image: KImage; url: string; onState?: (s: ItemState) => void; busy: boolean }) {
  return (
    <div className="card item">
      <div className="row top">
        <img className="thumb" src={url} alt={image.caption ?? "Knowledge image"} loading="lazy" />
        <div className="grow stack tight">
          <div className="row">
            <Badge tone={stateTone(image.state)}>{ITEM_STATE[image.state]}</Badge>
            {image.screen_reasons.map((r, i) => <Badge key={i} tone="warn">{sentence(r)}</Badge>)}
          </div>
          {image.caption && <div>{image.caption}</div>}
          {image.ocr_text && <div className="hint">Text in the image: {Format.truncate(image.ocr_text, 300)}</div>}
        </div>
        <div className="row">
          {onState && image.state !== "approved" && <button type="button" className="small" disabled={busy} onClick={() => onState("approved")}>Approve</button>}
          {onState && image.state !== "excluded" && <button type="button" className="small danger" disabled={busy} onClick={() => onState("excluded")}>Exclude</button>}
        </div>
      </div>
    </div>
  );
}

function ImagesTab({ botId }: { botId: string }) {
  const api = useApi();
  const qc = useQueryClient();
  const [state, setState] = useState("");
  const list = usePagedList<KImage>(["images", botId, state], (cursor) => api.images(botId, { state, limit: 50, cursor }));
  const setItem = useMutation({ mutationFn: ({ id, s }: { id: string; s: ItemState }) => api.setItemState("image", id, s), onSuccess: () => qc.invalidateQueries({ queryKey: ["images", botId] }) });
  const editable = useAuth().can("knowledge", "edit");
  return (
    <>
      <div className="row bottom filter-row table-filters">
        <StateFilter value={state} onChange={setState} />
      </div>
      <ErrorNote error={list.error || setItem.error} />
      {list.isPending && <Loading label="Loading images" />}
      {!list.isPending && !list.error && list.items.length === 0 && (
        <Empty action={state ? <button type="button" className="small" onClick={() => setState("")}>Clear filter</button> : undefined}>
          {state ? "No images in this state." : "No images yet. Images inside your files and pages are collected here when a source is read."}
        </Empty>
      )}
      {list.items.map((i) => (
        <ImageCard key={i.id} image={i} url={api.imageFileUrl(i.id)} busy={setItem.isPending} onState={editable ? (s) => setItem.mutate({ id: i.id, s }) : undefined} />
      ))}
      <LoadMore hasMore={list.hasMore} loading={list.loadingMore} onClick={list.loadMore} />
    </>
  );
}

function ReviewTab({ botId }: { botId: string }) {
  const api = useApi();
  const qc = useQueryClient();
  const [type, setType] = useState("");
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const list = usePagedList<ReviewItem>(["review", botId, type], (cursor) => api.review(botId, { type, limit: 50, cursor }));
  const keyOf = (r: ReviewItem) => `${r.type}:${r.item.id}`;
  const decide = useMutation({
    mutationFn: ({ items, action }: { items: ReviewItem[]; action: "approve" | "exclude" }) => api.decide(botId, items.map((r) => ({ type: r.type, id: r.item.id })), action),
    onSuccess: () => {
      setPicked(new Set());
      void qc.invalidateQueries({ queryKey: ["review", botId] });
      void qc.invalidateQueries({ queryKey: ["overview"] });
    },
  });
  const chosen = list.items.filter((r) => picked.has(keyOf(r)));
  const toggle = (r: ReviewItem) =>
    setPicked((p) => {
      const n = new Set(p);
      const k = keyOf(r);
      if (n.has(k)) n.delete(k);
      else n.add(k);
      return n;
    });
  const act = (items: ReviewItem[], action: "approve" | "exclude") => items.length > 0 && items.length <= 500 && decide.mutate({ items, action });
  const editable = useAuth().can("knowledge", "edit");
  const onState = (r: ReviewItem) => (editable ? (s: ItemState) => act([r], s === "approved" ? "approve" : "exclude") : undefined);
  return (
    <>
      <div className="row bottom filter-row table-filters">
        <SelectField label="Show" value={type} onChange={setType} placeholder="Passages and images" options={[{ value: "chunk", label: "Passages" }, { value: "image", label: "Images" }]} />
        {editable && <>
          <button type="button" onClick={() => setPicked(new Set(list.items.map(keyOf)))} disabled={list.items.length === 0}>Select all shown</button>
          <button type="button" onClick={() => setPicked(new Set())} disabled={picked.size === 0}>Clear selection</button>
          <button type="button" className="primary" disabled={chosen.length === 0 || decide.isPending} onClick={() => act(chosen, "approve")}>{chosen.length ? `Approve ${chosen.length}` : "Approve"}</button>
          <button type="button" className="danger" disabled={chosen.length === 0 || decide.isPending} onClick={() => act(chosen, "exclude")}>{chosen.length ? `Exclude ${chosen.length}` : "Exclude"}</button>
        </>}
      </div>
      <ErrorNote error={list.error || decide.error} />
      <p className="tab-intro">Screening held these back because they might not be safe to answer from. Approve what the bot may use, and exclude the rest.</p>
      {decide.data && decide.data.missing.length > 0 && (
        <Banner tone="warn">
          {decide.data.missing.length === 1 ? "1 item was" : `${decide.data.missing.length} items were`} already removed, so nothing changed for {decide.data.missing.length === 1 ? "it" : "them"}. The rest were saved.
        </Banner>
      )}
      {list.isPending && <Loading label="Loading items to review" />}
      {!list.isPending && !list.error && list.items.length === 0 && <Empty>Nothing is waiting for review. New passages and images that screening holds back will show up here.</Empty>}
      {list.items.map((r) => (
        <div key={keyOf(r)} className="row top review-row">
          {editable && <input type="checkbox" aria-label={`Select ${r.type === "chunk" ? "passage" : "image"} ${r.item.id}`} checked={picked.has(keyOf(r))} onChange={() => toggle(r)} />}
          <div className="grow">
            {r.type === "chunk" ? (
              <ChunkCard chunk={r.item} busy={decide.isPending} onState={onState(r)} />
            ) : (
              <ImageCard image={r.item} url={api.imageFileUrl(r.item.id)} busy={decide.isPending} onState={onState(r)} />
            )}
          </div>
        </div>
      ))}
      <LoadMore hasMore={list.hasMore} loading={list.loadingMore} onClick={list.loadMore} />
    </>
  );
}

/** What the answer model gets around a passage: its whole section, or its neighbours. */
function PassageContext({ passage }: { passage: PreviewPassage }) {
  const parts = passage.section
    ? [{ label: "Section", text: passage.section }]
    : [
        { label: "Before", text: passage.context_before },
        { label: "After", text: passage.context_after },
      ].filter((part) => part.text);
  if (parts.length === 0) return null;
  return (
    <details>
      <summary>Text sent along with it</summary>
      {parts.map((part) => (
        <div key={part.label}>
          <div className="hint">{part.label}</div>
          <div className="pre-wrap">{Format.truncate(part.text, 1200)}</div>
        </div>
      ))}
    </details>
  );
}

function RetrievalTab({ botId }: { botId: string }) {
  const api = useApi();
  const [question, setQuestion] = useState("");
  const [topK, setTopK] = useState("6");
  const k = Number(topK);
  const valid = question.trim().length >= 1 && question.length <= 500 && Number.isInteger(k) && k >= 1 && k <= 20;
  const run = useMutation({ mutationFn: () => api.retrievalPreview(botId, question.trim(), k) });
  return (
    <>
      <form
        className="row form-row"
        onSubmit={(e) => {
          e.preventDefault();
          if (valid) run.mutate();
        }}
      >
        <div className="grow">
          <TextField label="Question" value={question} onChange={setQuestion} maxLength={500} placeholder="Ask what a visitor might ask" />
        </div>
        <div className="narrow">
          <TextField label="Passages to return" value={topK} onChange={setTopK} inputMode="numeric" error={Number.isInteger(k) && k >= 1 && k <= 20 ? undefined : "Enter 1 to 20."} />
        </div>
        <button className="primary" type="submit" disabled={!valid || run.isPending}>{run.isPending ? "Searching…" : "Search"}</button>
      </form>
      {!run.data && !run.isPending && !run.error && <p className="tab-intro">Type a question to see which approved passages the bot would read before it answers. Nothing is sent to a visitor and no model is called for the reply.</p>}
      <ErrorNote error={run.error} />
      {run.data && (
        <>
          <h3>Passages the bot would see ({run.data.passages.length})</h3>
          {run.data.passages.length === 0 && <Empty>No approved passage matches this question, so the bot would say it does not know. Add a source that covers it, or approve held passages.</Empty>}
          {run.data.passages.map((p) => (
            <div key={p.chunk.id} className="passage">
              <div className="hint">
                Score {p.score.toFixed(4)} · meaning rank {p.rank_vector ?? Format.dash} · word rank {p.rank_text ?? Format.dash} <ViaBadge via={p.via} matched={p.matched} />
              </div>
              <div className="pre-wrap">{Format.truncate(p.chunk.text, 600)}</div>
              <PassageContext passage={p} />
            </div>
          ))}
          {run.data.images.length > 0 && (
            <>
              <h3>Images</h3>
              <div className="row">
                {run.data.images.map((img) => (
                  <img key={img.id} className="thumb" src={api.imageFileUrl(img.id)} alt={img.caption ?? "Knowledge image"} />
                ))}
              </div>
            </>
          )}
        </>
      )}
    </>
  );
}
