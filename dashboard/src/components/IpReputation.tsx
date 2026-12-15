import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { ApiError } from "../api/client";
import type { IpReputation as Report } from "../api/types";
import { useApi, useAuth } from "../app/context";
import { Format } from "../lib/format";
import { IP_INTEL_PROBLEM } from "../pages/copy";
import { Badge, Banner, ErrorNote, Loading, type Tone } from "./ui";

/*
 * What AbuseIPDB knows about one address: how many people reported it, who runs the network,
 * and whether it is a Tor exit. Used in the request drawer and on the Bans page.
 *
 * The lookup opens by itself: the server keeps each answer for a day, so showing the panel
 * rarely costs a call to AbuseIPDB. Refresh asks AbuseIPDB again.
 */

/** The rules behind the panel (tone, what to list, where to link), kept apart from the markup so they can be tested on their own. */
export class Reputation {
  /** How many categories and hostnames are listed before the rest are summed up as "and N more". */
  static readonly SHOWN = 6;
  /** Every reputation lookup lives under this query key, so saving a new key can refresh them all. */
  static readonly LOOKUPS = ["ip-intel", "lookup"] as const;
  static readonly SETTINGS = ["ip-intel", "settings"] as const;

  /** Only links that really go to AbuseIPDB are followed; anything else falls back to the address's own page there. */
  private static readonly SAFE_LINK = /^https:\/\/(www\.)?abuseipdb\.com\//i;
  /** Errors that come back the same however often you ask. */
  private static readonly FINAL = new Set(["invalid_ip", "ip_intel_not_configured", "ip_intel_key_rejected"]);

  static lookupKey(ip: string | null) {
    return [...Reputation.LOOKUPS, ip] as const;
  }

  /** 0 is clean, 1 to 49 is worth a look, 50 and up is most likely abusive. */
  static tone(score: number): Tone {
    if (!Number.isFinite(score)) return "";
    if (score >= 50) return "bad";
    return score > 0 ? "warn" : "ok";
  }

  /** The most-reported categories first, at most SHOWN of them. */
  static topCategories(categories: Report["categories"] | null | undefined): Report["categories"] {
    return [...(categories ?? [])].sort((a, b) => (b.count || 0) - (a.count || 0)).slice(0, Reputation.SHOWN);
  }

  static reportUrl(r: Pick<Report, "ip" | "report_url">): string {
    return typeof r.report_url === "string" && Reputation.SAFE_LINK.test(r.report_url) ? r.report_url : `https://www.abuseipdb.com/check/${encodeURIComponent(r.ip)}`;
  }

  /** The calm, specific sentence for an error the lookup is known to give, or null for anything else. */
  static problem(error: unknown): string | null {
    return error instanceof ApiError ? (IP_INTEL_PROBLEM[error.code] ?? null) : null;
  }

  /** Whether trying again could help. A private address or a missing or refused key will give the same answer. */
  static retryable(error: unknown): boolean {
    return !(error instanceof ApiError && Reputation.FINAL.has(error.code));
  }
}

/** AbuseIPDB's view of `ip`. Renders nothing without an address, or when the account cannot read the request log. */
export function IpReputation({ ip }: { ip: string | null | undefined }) {
  const api = useApi();
  const qc = useQueryClient();
  const { can } = useAuth();
  const address = ip?.trim() || null;
  // Lookups belong to the request log; asking without access would be refused and look like a role change.
  const enabled = address !== null && can("requests", "view");
  const key = Reputation.lookupKey(address);
  const q = useQuery({
    queryKey: key,
    queryFn: () => api.ipReputation(address!),
    enabled,
    staleTime: 5 * 60_000,
    // None of these failures (no key, limit used up, AbuseIPDB down) clears up within seconds; Try again and Refresh are there for later.
    retry: false,
  });
  const refresh = useMutation({ mutationFn: () => api.ipReputation(address!, true), onSuccess: (next) => qc.setQueryData(key, next) });
  if (!enabled) return null;
  return (
    <section className="ip-rep" aria-label={`AbuseIPDB reputation for ${address}`}>
      {q.isPending ? (
        <Loading label="Checking AbuseIPDB" />
      ) : q.data ? (
        <ReputationReport report={q.data} refreshing={refresh.isPending} onRefresh={() => refresh.mutate()} />
      ) : (
        <>
          <ReputationProblem error={q.error} />
          {Reputation.retryable(q.error) && (
            <div className="row">
              <button type="button" className="small" disabled={q.isFetching} onClick={() => void q.refetch()}>
                {q.isFetching ? "Trying again…" : "Try again"}
              </button>
            </div>
          )}
        </>
      )}
      {refresh.error && <ReputationProblem error={refresh.error} />}
    </section>
  );
}

/** One answer from AbuseIPDB, laid out as a short key-value list with the score up top. */
function ReputationReport({ report: r, refreshing, onRefresh }: { report: Report; refreshing: boolean; onRefresh: () => void }) {
  const categories = r.categories ?? [];
  const hostnames = r.hostnames ?? [];
  const top = Reputation.topCategories(categories);
  const moreHosts = hostnames.length - Reputation.SHOWN;
  const moreCategories = categories.length - top.length;
  const reporters = r.distinct_reporters;
  return (
    <>
      <div className="row between">
        <div className="row">
          <Badge tone={Reputation.tone(r.abuse_confidence_score)}>{Format.pct(r.abuse_confidence_score / 100, 0)} abuse confidence</Badge>
          {r.is_tor && <Badge tone="warn">Tor exit node</Badge>}
          {r.is_whitelisted && <Badge tone="info">Whitelisted by AbuseIPDB</Badge>}
        </div>
        <div className="row">
          <button type="button" className="small" disabled={refreshing} onClick={onRefresh}>
            {refreshing ? "Refreshing…" : "Refresh"}
          </button>
          <a href={Reputation.reportUrl(r)} target="_blank" rel="noopener noreferrer">
            Open on AbuseIPDB
          </a>
        </div>
      </div>
      <dl className="kv">
        <dt>Reports</dt>
        <dd>
          {Format.int(r.total_reports)} from {Format.int(reporters)} {reporters === 1 ? "reporter" : "reporters"}
        </dd>
        <dt>Last reported</dt>
        <dd>{r.last_reported_at ? Format.dateTime(r.last_reported_at) : r.total_reports > 0 ? Format.dash : "Never"}</dd>
        <dt>Usage type</dt>
        <dd>{r.usage_type || Format.dash}</dd>
        <dt>ISP</dt>
        <dd>{r.isp || Format.dash}</dd>
        <dt>Domain</dt>
        <dd className="mono">{r.domain || Format.dash}</dd>
        <dt>Country</dt>
        <dd>{r.country_code || Format.dash}</dd>
        <dt>Hostnames</dt>
        <dd>
          {hostnames.length === 0
            ? Format.dash
            : hostnames.slice(0, Reputation.SHOWN).map((h, i) => (
                // 253 characters is the longest a real hostname can be.
                <div key={i} className="mono">{Format.truncate(h, 253)}</div>
              ))}
          {moreHosts > 0 && <div className="hint">and {Format.int(moreHosts)} more</div>}
        </dd>
      </dl>
      {top.length > 0 && (
        <div className="row" role="list" aria-label="Most reported for">
          {top.map((c, i) => (
            <span role="listitem" key={`${c.id}-${i}`}>
              <Badge>
                {Format.truncate(c.name, 60)} · {Format.int(c.count)}
              </Badge>
            </span>
          ))}
          {moreCategories > 0 && <span className="hint">and {Format.int(moreCategories)} more</span>}
        </div>
      )}
      <p className="hint">
        Checked <time dateTime={r.checked_at} title={Format.dateTime(r.checked_at)}>{Format.relative(r.checked_at)}</time>
        {r.cached ? " (cached)" : ""}.
      </p>
    </>
  );
}

/** For key problems: what to do in Access and security, and what to ask for when you cannot change it yourself. */
const KEY_FIX: Record<string, { action: string; ask: string }> = {
  ip_intel_not_configured: { action: "Add a key in Access and security", ask: "add one" },
  ip_intel_key_rejected: { action: "Check the key in Access and security", ask: "check it" },
};

/** A failed lookup: a quiet line for private addresses, a short note with the next step for the rest. */
function ReputationProblem({ error }: { error: unknown }) {
  const { can } = useAuth();
  const text = Reputation.problem(error);
  if (!text || !(error instanceof ApiError)) return <ErrorNote error={error} />;
  if (error.code === "invalid_ip") return <p className="hint">{text}</p>;
  const fix = KEY_FIX[error.code];
  const canEdit = can("settings", "edit");
  return (
    <Banner tone={error.code === "ip_intel_not_configured" ? "info" : "warn"}>
      {text}
      {fix && can("settings", "view") && (
        <>
          {" "}
          <Link to="/security#abuseipdb">{canEdit ? fix.action : "See Access and security"}</Link>.
        </>
      )}
      {fix && !canEdit && ` Ask someone who can change settings to ${fix.ask}.`}
      {error.code === "ip_intel_rate_limited" && (error.retryAfter !== null ? ` Try again in ${Format.duration(error.retryAfter)}.` : " Try again later.")}
    </Banner>
  );
}
