import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ApiError } from "../api/client";
import type { Admin, IpReputation as Report } from "../api/types";
import { Access } from "../lib/access";
import { sampleUser } from "../test/fixtures";
import { json, renderWithApi, type Route } from "../test/render";
import { IpReputation, Reputation } from "./IpReputation";

/*
 * The AbuseIPDB panel on its own: every answer the lookup can give, every way it can fail,
 * and junk the API should never send but might.
 */

const IP = "203.0.113.7";
const LOOKUP = "/ip-intel/lookup";

function report(extra: Partial<Report> = {}): Report {
  return {
    ip: IP,
    abuse_confidence_score: 87,
    total_reports: 1234,
    distinct_reporters: 56,
    last_reported_at: "2026-12-14T08:30:00Z",
    country_code: "NL",
    usage_type: "Data Center/Web Hosting/Transit",
    isp: "Example Hosting B.V.",
    domain: "example-hosting.nl",
    hostnames: ["scanner-1.example-hosting.nl", "mail.example-hosting.nl"],
    is_tor: false,
    is_whitelisted: false,
    categories: [
      { id: 18, name: "Brute-Force", count: 40 },
      { id: 22, name: "SSH", count: 300 },
      { id: 14, name: "Port Scan", count: 12 },
    ],
    checked_at: new Date(Date.now() - 3 * 3600_000).toISOString(),
    cached: true,
    report_url: `https://www.abuseipdb.com/check/${IP}`,
    ...extra,
  };
}

const minimal: Report = {
  ip: IP,
  abuse_confidence_score: 0,
  total_reports: 0,
  distinct_reporters: 0,
  last_reported_at: null,
  country_code: null,
  usage_type: null,
  isp: null,
  domain: null,
  hostnames: [],
  is_tor: false,
  is_whitelisted: null,
  categories: [],
  checked_at: new Date().toISOString(),
  cached: false,
  report_url: `https://www.abuseipdb.com/check/${IP}`,
};

const err = (status: number, code: string, message: string, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify({ error: { code, message }, request_id: `req-${code}` }), { status, headers: { "Content-Type": "application/json", ...headers } });

/** A response that never arrives, to hold the panel in its loading state. */
const never = () => new Promise<Response>(() => undefined) as unknown as Response;

/** Signed in as `admin`; each lookup gets the next answer from `answers` (the last one repeats). */
function backend(answers: (() => Response)[], admin: Admin = sampleUser("owner")): Route {
  let n = 0;
  return (_m, p) => {
    if (p === "/auth/me") return json(200, { admin, csrf_token: "c" });
    if (p === LOOKUP) return answers[Math.min(n++, answers.length - 1)]!();
    return undefined;
  };
}

const panel = () => screen.findByRole("region", { name: `AbuseIPDB reputation for ${IP}` });
const lookups = (calls: { path: string }[]) => calls.filter((c) => c.path.startsWith(LOOKUP));

describe("Reputation rules", () => {
  it.each([
    [0, "ok"], [1, "warn"], [49, "warn"], [50, "bad"], [100, "bad"], [5000, "bad"], [-3, "ok"], [Number.NaN, ""], [Number.POSITIVE_INFINITY, ""],
  ])("gives score %s the %s tone", (score, tone) => {
    expect(Reputation.tone(score)).toBe(tone);
  });

  it("lists the most reported categories first and stops at six", () => {
    const many = Array.from({ length: 5000 }, (_, i) => ({ id: i, name: `C${i}`, count: i }));
    const top = Reputation.topCategories(many);
    expect(top.map((c) => c.count)).toEqual([4999, 4998, 4997, 4996, 4995, 4994]);
    expect(Reputation.topCategories([])).toEqual([]);
    expect(Reputation.topCategories(null)).toEqual([]);
    // The input is left as it was.
    expect(many[0]!.count).toBe(0);
  });

  it("only links to AbuseIPDB itself", () => {
    expect(Reputation.reportUrl({ ip: IP, report_url: "https://www.abuseipdb.com/check/203.0.113.7" })).toBe("https://www.abuseipdb.com/check/203.0.113.7");
    expect(Reputation.reportUrl({ ip: IP, report_url: "https://abuseipdb.com/check/203.0.113.7" })).toBe("https://abuseipdb.com/check/203.0.113.7");
    for (const bad of ["javascript:alert(1)", "http://www.abuseipdb.com/check/x", "https://abuseipdb.com.evil.example/", "https://evil.example/?https://www.abuseipdb.com/", "", null]) {
      expect(Reputation.reportUrl({ ip: "2001:db8::1", report_url: bad as string })).toBe("https://www.abuseipdb.com/check/2001%3Adb8%3A%3A1");
    }
  });

  it("knows which failures have their own words and which are worth retrying", () => {
    expect(Reputation.problem(new ApiError(409, "ip_intel_not_configured", null))).toMatch(/no AbuseIPDB key is set/);
    expect(Reputation.problem(new ApiError(500, "internal", null))).toBeNull();
    expect(Reputation.problem(new Error("boom"))).toBeNull();
    expect(Reputation.retryable(new ApiError(400, "invalid_ip", null))).toBe(false);
    expect(Reputation.retryable(new ApiError(502, "ip_intel_key_rejected", null))).toBe(false);
    expect(Reputation.retryable(new ApiError(502, "ip_intel_unavailable", null))).toBe(true);
    expect(Reputation.retryable(new ApiError(429, "ip_intel_rate_limited", null))).toBe(true);
    expect(Reputation.retryable(new Error("boom"))).toBe(true);
  });
});

describe("IpReputation panel", () => {
  it.each([null, undefined, "", "   "])("renders nothing and asks nothing for %j", async (ip) => {
    const { calls, container } = renderWithApi(<IpReputation ip={ip} />, backend([() => json(200, report())]));
    await waitFor(() => expect(calls.some((c) => c.path === "/auth/me")).toBe(true));
    expect(container).toBeEmptyDOMElement();
    expect(lookups(calls)).toHaveLength(0);
  });

  it("renders nothing for an account that cannot read the request log", async () => {
    const admin = sampleUser("custom", { permissions: { ...Access.none.permissions, bans: "view" } });
    const { calls, container } = renderWithApi(<IpReputation ip={IP} />, backend([() => json(200, report())], admin));
    await waitFor(() => expect(calls.some((c) => c.path === "/auth/me")).toBe(true));
    expect(container).toBeEmptyDOMElement();
    expect(lookups(calls)).toHaveLength(0);
  });

  it("says it is checking while the answer is on its way", async () => {
    renderWithApi(<IpReputation ip={IP} />, backend([never]));
    expect(await within(await panel()).findByRole("status")).toHaveTextContent("Checking AbuseIPDB");
  });

  it("shows everything AbuseIPDB knows, asking once with the cached answer allowed", async () => {
    const { calls } = renderWithApi(<IpReputation ip={` ${IP} `} />, backend([() => json(200, report())]));
    const box = await panel();
    const score = await within(box).findByText("87% abuse confidence");
    expect(score).toHaveClass("badge", "bad");
    expect(within(box).getByText("1,234 from 56 reporters")).toBeInTheDocument();
    expect(within(box).getByText("Data Center/Web Hosting/Transit")).toBeInTheDocument();
    expect(within(box).getByText("Example Hosting B.V.")).toBeInTheDocument();
    expect(within(box).getByText("example-hosting.nl")).toBeInTheDocument();
    expect(within(box).getByText("NL")).toBeInTheDocument();
    expect(within(box).getByText("scanner-1.example-hosting.nl")).toBeInTheDocument();
    expect(within(box).getByText("mail.example-hosting.nl")).toBeInTheDocument();
    expect(within(box).queryByText("Tor exit node")).toBeNull();
    expect(within(box).queryByText("Whitelisted by AbuseIPDB")).toBeNull();
    const categories = within(box).getByRole("list", { name: "Most reported for" });
    expect(within(categories).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["SSH · 300", "Brute-Force · 40", "Port Scan · 12"]);
    expect(box).toHaveTextContent(/Checked 3 hours ago \(cached\)\./);
    const link = within(box).getByRole("link", { name: "Open on AbuseIPDB" });
    expect(link).toHaveAttribute("href", `https://www.abuseipdb.com/check/${IP}`);
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    expect(lookups(calls).map((c) => c.path)).toEqual([`${LOOKUP}?ip=${IP}&refresh=false`]);
  });

  it("copes with an answer that is mostly empty", async () => {
    renderWithApi(<IpReputation ip={IP} />, backend([() => json(200, minimal)]));
    const box = await panel();
    expect(await within(box).findByText("0% abuse confidence")).toHaveClass("ok");
    expect(within(box).getByText("0 from 0 reporters")).toBeInTheDocument();
    expect(within(box).getByText("Never")).toBeInTheDocument();
    // Usage type, ISP, domain, country and hostnames all fall back to a dash.
    expect(within(box).getAllByText("—")).toHaveLength(5);
    expect(within(box).queryByRole("list", { name: "Most reported for" })).toBeNull();
    expect(within(box).queryByText(/Whitelisted/)).toBeNull();
    expect(box).toHaveTextContent(/Checked just now\./);
    expect(box).not.toHaveTextContent("(cached)");
  });

  it("uses the singular for one reporter and a dash when a reported address has no date", async () => {
    renderWithApi(<IpReputation ip={IP} />, backend([() => json(200, report({ total_reports: 1, distinct_reporters: 1, last_reported_at: null }))]));
    const box = await panel();
    expect(await within(box).findByText("1 from 1 reporter")).toBeInTheDocument();
    expect(within(box).queryByText("Never")).toBeNull();
  });

  it.each([
    [0, "ok"], [49, "warn"], [50, "bad"], [100, "bad"],
  ])("colours a score of %s as %s", async (score, tone) => {
    renderWithApi(<IpReputation ip={IP} />, backend([() => json(200, report({ abuse_confidence_score: score }))]));
    expect(await within(await panel()).findByText(`${score}% abuse confidence`)).toHaveClass("badge", tone);
  });

  it("flags Tor exit nodes and whitelisted addresses", async () => {
    renderWithApi(<IpReputation ip={IP} />, backend([() => json(200, report({ is_tor: true, is_whitelisted: true }))]));
    const box = await panel();
    expect(await within(box).findByText("Tor exit node")).toHaveClass("warn");
    expect(within(box).getByText("Whitelisted by AbuseIPDB")).toHaveClass("info");
  });

  it("asks AbuseIPDB again on Refresh and shows the fresh answer", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(
      <IpReputation ip={IP} />,
      backend([() => json(200, report()), () => json(200, report({ abuse_confidence_score: 12, cached: false, checked_at: new Date().toISOString() }))]),
    );
    const box = await panel();
    await within(box).findByText("87% abuse confidence");
    await user.click(within(box).getByRole("button", { name: "Refresh" }));
    expect(await within(box).findByText("12% abuse confidence")).toHaveClass("warn");
    expect(box).toHaveTextContent(/Checked just now\./);
    expect(lookups(calls).map((c) => c.path)).toEqual([`${LOOKUP}?ip=${IP}&refresh=false`, `${LOOKUP}?ip=${IP}&refresh=true`]);
  });

  it("keeps the last answer when a refresh hits the daily limit", async () => {
    const user = userEvent.setup();
    renderWithApi(<IpReputation ip={IP} />, backend([() => json(200, report()), () => err(429, "ip_intel_rate_limited", "Rate limited")]));
    const box = await panel();
    await within(box).findByText("87% abuse confidence");
    await user.click(within(box).getByRole("button", { name: "Refresh" }));
    expect(await within(box).findByText(/lookup limit is used up for now\. Try again later\./)).toBeInTheDocument();
    expect(within(box).getByText("87% abuse confidence")).toBeInTheDocument();
    expect(within(box).queryByRole("alert")).toBeNull();
  });

  it("says nothing loud for a private or reserved address", async () => {
    renderWithApi(<IpReputation ip="192.168.1.20" />, backend([() => err(400, "invalid_ip", "Not a public address")]));
    const box = await screen.findByRole("region", { name: "AbuseIPDB reputation for 192.168.1.20" });
    expect(await within(box).findByText(/only knows public addresses/)).toHaveClass("hint");
    expect(within(box).queryByRole("alert")).toBeNull();
    expect(within(box).queryByRole("button")).toBeNull();
  });

  it("points people who can change settings to where the key goes", async () => {
    renderWithApi(<IpReputation ip={IP} />, backend([() => err(409, "ip_intel_not_configured", "Not configured")]));
    const box = await panel();
    const link = await within(box).findByRole("link", { name: "Add a key in Access and security" });
    expect(link).toHaveAttribute("href", "/security#abuseipdb");
    expect(within(box).getByRole("status")).toHaveClass("banner", "info");
    expect(box).not.toHaveTextContent("Ask someone");
    expect(within(box).queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("lets settings viewers see where the key lives and tells them who can add it", async () => {
    const admin = sampleUser("custom", { permissions: { ...Access.none.permissions, requests: "view", settings: "view" } });
    renderWithApi(<IpReputation ip={IP} />, backend([() => err(409, "ip_intel_not_configured", "Not configured")], admin));
    const box = await panel();
    expect(await within(box).findByRole("link", { name: "See Access and security" })).toHaveAttribute("href", "/security#abuseipdb");
    expect(box).toHaveTextContent("Ask someone who can change settings to add one.");
  });

  it("gives no settings link to people who cannot see settings", async () => {
    renderWithApi(<IpReputation ip={IP} />, backend([() => err(409, "ip_intel_not_configured", "Not configured")], sampleUser("viewer")));
    const box = await panel();
    expect(await within(box).findByText(/no AbuseIPDB key is set\. Ask someone who can change settings to add one\./)).toBeInTheDocument();
    expect(within(box).queryByRole("link")).toBeNull();
  });

  it("says when the daily limit resets, if the server says", async () => {
    renderWithApi(<IpReputation ip={IP} />, backend([() => err(429, "ip_intel_rate_limited", "Rate limited", { "Retry-After": "7200" })]));
    const box = await panel();
    expect(await within(box).findByText(/lookup limit is used up for now\. Try again in 2 hours\./)).toBeInTheDocument();
    expect(within(box).getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("sends people to the key when AbuseIPDB refuses it", async () => {
    renderWithApi(<IpReputation ip={IP} />, backend([() => err(502, "ip_intel_key_rejected", "Key rejected")]));
    const box = await panel();
    expect(await within(box).findByText(/did not accept the saved key/)).toBeInTheDocument();
    expect(within(box).getByRole("link", { name: "Check the key in Access and security" })).toBeInTheDocument();
    expect(within(box).getByRole("status")).toHaveClass("warn");
    expect(within(box).queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("offers to try again when AbuseIPDB is down, without retrying by itself", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<IpReputation ip={IP} />, backend([() => err(502, "ip_intel_unavailable", "Upstream down"), () => json(200, report())]));
    const box = await panel();
    expect(await within(box).findByText(/not answering right now/)).toBeInTheDocument();
    expect(lookups(calls)).toHaveLength(1);
    await user.click(within(box).getByRole("button", { name: "Try again" }));
    expect(await within(box).findByText("87% abuse confidence")).toBeInTheDocument();
    expect(lookups(calls)).toHaveLength(2);
  });

  it("shows any other failure the usual way, with its request id", async () => {
    renderWithApi(<IpReputation ip={IP} />, backend([() => err(500, "internal", "Something broke")]));
    const box = await panel();
    const alert = await within(box).findByRole("alert");
    expect(alert).toHaveTextContent("Something broke");
    expect(alert).toHaveTextContent("req-internal");
    expect(within(box).getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("survives an answer that is not JSON at all", async () => {
    renderWithApi(<IpReputation ip={IP} />, backend([() => new Response("<html>bad gateway</html>", { status: 502 })]));
    expect(await within(await panel()).findByRole("alert")).toHaveTextContent("The server is not answering right now.");
  });

  it("keeps absurd answers readable: thousands of categories and hostnames, huge strings, odd numbers", async () => {
    const huge = "a".repeat(10_000);
    const answer = report({
      abuse_confidence_score: 5000,
      total_reports: -4,
      categories: Array.from({ length: 5000 }, (_, i) => ({ id: i % 3, name: i === 4999 ? huge : `Category ${i}`, count: i })),
      hostnames: [`${huge}.example`, ...Array.from({ length: 4999 }, (_, i) => `h${i}.example`)],
      isp: huge,
      domain: huge,
      usage_type: "<script>alert(1)</script>",
      checked_at: "not a date",
      report_url: "javascript:alert(1)",
    });
    renderWithApi(<IpReputation ip={IP} />, backend([() => json(200, answer)]));
    const box = await panel();
    expect(await within(box).findByText("5000% abuse confidence")).toHaveClass("bad");
    const categories = within(box).getByRole("list", { name: "Most reported for" });
    const items = within(categories).getAllByRole("listitem");
    expect(items).toHaveLength(Reputation.SHOWN);
    // The most reported one has a 10,000-character name: it is cut to 60 characters.
    expect(items[0]!.textContent).toBe(`${"a".repeat(60)}… · 4,999`);
    expect(within(box).getByText("and 4,994 more", { selector: ".row > .hint" })).toBeInTheDocument();
    expect(within(box).getByText("h4.example")).toBeInTheDocument();
    expect(within(box).queryByText("h5.example")).toBeNull();
    expect(within(box).getByText(`${"a".repeat(253)}…`)).toBeInTheDocument();
    expect(within(box).getByText("and 4,994 more", { selector: "dd > .hint" })).toBeInTheDocument();
    // Server text stays text.
    expect(within(box).getByText("<script>alert(1)</script>")).toBeInTheDocument();
    expect(box.querySelector("script")).toBeNull();
    expect(box.textContent?.endsWith("Checked — (cached).")).toBe(true);
    expect(within(box).getByRole("link", { name: "Open on AbuseIPDB" })).toHaveAttribute("href", `https://www.abuseipdb.com/check/${IP}`);
  });
});
