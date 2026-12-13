import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { Ban, ScoreHistory } from "../api/types";
import { sampleUser } from "../test/fixtures";
import { json, renderWithApi, type Route } from "../test/render";
import { BansPage } from "./Bans";
import { banReason, signalSummary, signalTotals } from "./copy";

/*
 * Graded bans on the Bans page: why each ban happened, lifting one as a mistake,
 * and the score explanation.
 */

const page = (items: unknown[] = []) => json(200, { items, next_cursor: null });

function ban(extra: Partial<Ban> = {}): Ban {
  return {
    id: "b1",
    network: "203.0.113.7/32",
    ip_hash: "h1",
    scope: "bot",
    bot_id: "bot1",
    kind: "temporary",
    reason: "header_mismatch",
    starts_at: "2026-12-13T10:00:00Z",
    ends_at: "2026-12-13T11:00:00Z",
    created_by: null,
    flagged_for_permanent: false,
    evidence_request_ids: [11, 12],
    lifted_at: null,
    active: true,
    reference: "B-1A2B3C4D",
    signals: [
      { event: "off_topic", strength: "soft", points: 1.5, at: "2026-12-13T09:40:00Z" },
      { event: "injection", strength: "medium", points: 8, at: "2026-12-13T09:50:00Z" },
      { event: "abusive", strength: "medium", points: 6, at: "2026-12-13T09:55:00Z" },
      { event: "header_mismatch", strength: "hard", points: 8, at: "2026-12-13T10:00:00Z" },
    ],
    false_positive: false,
    lift_note: null,
    hard_points: 8,
    soft_points: 1.5,
    medium_events: 2,
    ...extra,
  };
}

function backend(routes: Record<string, (method: string, body: unknown) => Response>): Route {
  return (method, p, body) => {
    if (p === "/auth/me") return json(200, { admin: sampleUser("owner"), csrf_token: "c" });
    return routes[p]?.(method, body);
  };
}

describe("Ban wording", () => {
  it("writes automatic reasons in plain words and keeps typed reasons as they are", () => {
    expect(banReason("header_mismatch")).toBe("Forged request header");
    expect(banReason("off_topic")).toBe("Asked something off topic");
    expect(banReason("spam from a script")).toBe("spam from a script");
  });

  it("summarises hard, medium and soft evidence, falling back to the signals", () => {
    expect(signalSummary(signalTotals(ban()))).toBe("8 hard points, 2 medium events, 1.5 soft points");
    const old = { signals: [{ event: "tampering", strength: "hard" as const, points: 1, at: "" }] };
    expect(signalSummary(signalTotals(old))).toBe("1 hard point");
    expect(signalSummary({ hard: 0, medium: 0, soft: 0 })).toBeNull();
  });
});

describe("Bans page", () => {
  it("shows each ban's reference, why it happened and the signals behind it", async () => {
    const user = userEvent.setup();
    renderWithApi(<BansPage />, backend({ "/bans": () => page([ban()]) }));
    const row = (await screen.findByText("B-1A2B3C4D")).closest("tr")!;
    expect(row.querySelector(".ban-why .cell-text")).toHaveTextContent("Forged request header");
    expect(within(row).getByText("8 hard points, 2 medium events, 1.5 soft points")).toBeInTheDocument();
    await user.click(within(row).getByText("Show 4 signals"));
    expect(within(row).getByText("Asked something off topic")).toBeInTheDocument();
    expect(within(row).getByText("Tried to override the bot's instructions")).toBeInTheDocument();
    expect(within(row).getAllByText("Medium")).toHaveLength(2);
    expect(within(row).getByText("Hard")).toBeInTheDocument();
    expect(within(row).getByText(/2 linked requests/)).toBeInTheDocument();
  });

  it("copes with bans from before signals were recorded", async () => {
    const old = { ...ban(), reason: "spam", kind: "manual" } as Partial<Ban>;
    delete old.signals;
    delete old.hard_points;
    delete old.soft_points;
    delete old.medium_events;
    renderWithApi(<BansPage />, backend({ "/bans": () => page([old]) }));
    const row = (await screen.findByText("spam")).closest("tr")!;
    expect(within(row).getByText("Banned by hand")).toBeInTheDocument();
  });

  it("lifts plainly without a body", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<BansPage />, backend({ "/bans": () => page([ban()]), "/bans/b1/lift": () => json(200, ban({ active: false })) }));
    await user.click(await screen.findByRole("button", { name: "Lift" }));
    await user.click(screen.getByRole("button", { name: "Confirm lift" }));
    await screen.findByText("B-1A2B3C4D");
    const lift = calls.find((c) => c.path === "/bans/b1/lift");
    expect(lift?.method).toBe("POST");
    expect(lift?.body).toBeUndefined();
  });

  it("lifts as a mistake with a note", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<BansPage />, backend({ "/bans": () => page([ban()]), "/bans/b1/lift": () => json(200, ban({ active: false, false_positive: true })) }));
    await user.click(await screen.findByRole("button", { name: "Lift — it was a mistake" }));
    const dialog = screen.getByRole("dialog", { name: "Lift as a mistake" });
    expect(within(dialog).getByText(/will not count toward longer bans/)).toBeInTheDocument();
    await user.type(within(dialog).getByLabelText("Note (optional)"), "Office network, a security review");
    await user.click(within(dialog).getByRole("button", { name: "Lift as a mistake" }));
    expect(await screen.findByText("B-1A2B3C4D")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
    const lift = calls.find((c) => c.path === "/bans/b1/lift");
    expect(lift?.body).toEqual({ mistake: true, note: "Office network, a security review" });
  });

  it("sends no note when the note is left empty", async () => {
    const user = userEvent.setup();
    const { calls } = renderWithApi(<BansPage />, backend({ "/bans": () => page([ban()]), "/bans/b1/lift": () => json(200, ban()) }));
    await user.click(await screen.findByRole("button", { name: "Lift — it was a mistake" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Lift as a mistake" }));
    await screen.findByText("B-1A2B3C4D");
    expect(calls.find((c) => c.path === "/bans/b1/lift")?.body).toEqual({ mistake: true, note: null });
  });

  it("marks past bans that were lifted as a mistake", async () => {
    const user = userEvent.setup();
    const lifted = ban({ active: false, lifted_at: "2026-12-13T10:20:00Z", false_positive: true, lift_note: "Our own pentest" });
    renderWithApi(<BansPage />, backend({ "/bans": () => page([lifted]) }));
    await user.click(await screen.findByRole("tab", { name: "Past" }));
    const row = (await screen.findByText("Lifted as a mistake")).closest("tr")!;
    expect(within(row).getByText("Our own pentest")).toBeInTheDocument();
    expect(within(row).queryByRole("button", { name: /Lift/ })).toBeNull();
  });

  it("explains a score", async () => {
    const user = userEvent.setup();
    const explained: ScoreHistory = {
      ip_hash: "abcd1234",
      score: 28.5,
      state: "throttled",
      hard_points: 0,
      medium_events: 1,
      good_replies: 6,
      trusted: true,
      signals: [{ event: "header_mismatch", strength: "hard", points: 8, at: "2026-12-13T10:00:00Z" }],
    };
    renderWithApi(<BansPage />, backend({ "/bans": () => page(), "/scores/abcd1234": () => json(200, explained) }));
    await user.click(await screen.findByRole("tab", { name: "Score history" }));
    await user.type(screen.getByLabelText("IP hash"), "abcd1234");
    await user.click(screen.getByRole("button", { name: "Look up" }));
    expect(await screen.findByRole("heading", { name: "Current score: 28.5" })).toBeInTheDocument();
    expect(screen.getByText("Slowed down")).toBeInTheDocument();
    expect(screen.getByText("Good replies").closest(".stat")).toHaveTextContent("6");
    expect(screen.getByText("Trusted").closest(".stat")).toHaveTextContent("Yes");
    expect(screen.getByText("Medium events").closest(".stat")).toHaveTextContent("1");
    const signalRow = screen.getByText("Forged request header").closest("tr")!;
    expect(within(signalRow).getByText("+8")).toBeInTheDocument();
    expect(within(signalRow).getByText("Hard")).toBeInTheDocument();
  });
});
