import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { Admin, ModelInUse, Price, PriceCatalog } from "../api/types";
import { sampleUser } from "../test/fixtures";
import { json, renderWithApi, type Route } from "../test/render";
import { ProvidersPage } from "./Providers";

const remote: PriceCatalog = {
  auto_update: true,
  origin: "remote",
  bundled_version: "0.3.0",
  fetched_at: "2026-12-09T03:00:00Z",
  models: 1147,
  last_attempt_at: "2026-12-10T03:00:00Z",
  last_success_at: "2026-12-09T03:00:00Z",
  last_error: null,
};
const inUse: ModelInUse[] = [
  { provider_kind: "openai", model_name: "gpt-auto", state: "auto", price_id: null, input_per_mtok: "1", output_per_mtok: "2", bots: ["Sales"] },
  { provider_kind: "openai", model_name: "gpt-mine", state: "manual", price_id: "p-1", input_per_mtok: "9", output_per_mtok: "9", bots: ["Sales"] },
  { provider_kind: "ollama", model_name: "llama-local", state: "missing", price_id: null, input_per_mtok: null, output_per_mtok: null, bots: [] },
];
const rows: Price[] = [
  { id: "p-1", provider_kind: "openai", model_name: "gpt-mine", input_per_mtok: "9", output_per_mtok: "9", cache_read_per_mtok: "0", cache_write_per_mtok: "0", source: "manual" },
  { id: "p-2", provider_kind: "openai", model_name: "gpt-auto", input_per_mtok: "1", output_per_mtok: "2", cache_read_per_mtok: "0", cache_write_per_mtok: "0", source: "default" },
];

/** A fake backend for the pricing tab; `extra` answers writes. */
function backend(me: Admin, catalog: PriceCatalog = remote, extra: Route = () => undefined): Route {
  return (m, p, body) => {
    if (p === "/auth/me") return json(200, { admin: me, csrf_token: "c" });
    if (p === "/providers") return json(200, { items: [], next_cursor: null });
    if (p === "/prices/catalog" && m === "GET") return json(200, catalog);
    if (p === "/prices/in-use") return json(200, { items: inUse, next_cursor: null });
    if (p === "/prices/catalog/models") return json(200, { items: [{ provider_kind: "openai", model_name: "gpt-5-mini", input_per_mtok: "0.25", output_per_mtok: "2" }], next_cursor: null });
    if (p === "/prices" && m === "GET") return json(200, { items: rows, next_cursor: null });
    return extra(m, p, body);
  };
}

async function openPrices(me: Admin, catalog?: PriceCatalog, extra?: Route) {
  const user = userEvent.setup();
  const view = renderWithApi(<ProvidersPage />, backend(me, catalog, extra));
  await user.click(await screen.findByRole("tab", { name: "Price table" }));
  await screen.findByText("Automatic prices");
  return { user, ...view };
}

describe("Providers page: automatic prices", () => {
  it("labels every price source and warns about missing ones", async () => {
    await openPrices(sampleUser("owner"));
    expect(await screen.findByText(/Catalog downloaded/)).toBeInTheDocument();
    const inUseCard = (await screen.findByText("llama-local")).closest("table")!;
    const row = (name: string) => within(inUseCard).getByText(name).closest("tr")!;
    expect(within(row("gpt-auto")).getByText("Auto")).toBeInTheDocument();
    expect(within(row("gpt-mine")).getByText("Manual override")).toBeInTheDocument();
    expect(within(row("llama-local")).getByText("Missing price")).toBeInTheDocument();
    expect(within(row("llama-local")).getByRole("button", { name: "Set price" })).toBeInTheDocument();
    expect(screen.getByText(/1 model has no price/)).toBeInTheDocument();
  });

  it("shows a failed refresh with its reason and that old prices stay", async () => {
    await openPrices(sampleUser("owner"), { ...remote, last_error: "The download timed out." });
    expect(await screen.findByText(/The download timed out\./)).toBeInTheDocument();
    expect(screen.getByText(/previous prices are still in use/)).toBeInTheDocument();
  });

  it("says when only the built-in data is in use", async () => {
    await openPrices(sampleUser("owner"), { ...remote, origin: "bundled", fetched_at: null });
    expect(await screen.findByText(/data built into genai-prices 0\.3\.0/)).toBeInTheDocument();
  });

  it("refreshes now, reverts a manual price and turns auto updates off", async () => {
    const { user, calls } = await openPrices(sampleUser("owner"), remote, (m, p) => {
      if (m === "POST" && p === "/prices/catalog/refresh") return json(200, remote);
      if (m === "POST" && p === "/prices/p-1/revert") return json(200, rows[0]);
      if (m === "PATCH" && p === "/settings") return json(200, {});
      return undefined;
    });
    await user.click(screen.getByRole("button", { name: "Refresh now" }));
    expect(await screen.findByText("Prices are up to date.")).toBeInTheDocument();
    const inUseRow = (await screen.findAllByText("gpt-mine"))[0]!.closest("tr")!;
    await user.click(within(inUseRow).getByRole("button", { name: "Revert to auto" }));
    await user.click(screen.getByRole("switch", { name: /Update prices automatically/ }));
    const writes = calls.filter((c) => c.method !== "GET").map((c) => `${c.method} ${c.path}`);
    expect(writes).toEqual(["POST /prices/catalog/refresh", "POST /prices/p-1/revert", "PATCH /settings"]);
    expect(calls.find((c) => c.method === "PATCH")!.body).toEqual({ auto_price_updates: false });
  });

  it("is read-only without providers:edit", async () => {
    await openPrices(sampleUser("viewer"));
    await screen.findByText("llama-local");
    expect(screen.getByText(/View only\./)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Refresh now" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Revert to auto" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Set price" })).toBeNull();
    expect(screen.queryByRole("switch", { name: /Update prices automatically/ })).toBeNull();
    expect(screen.getByText(/Automatic daily updates are on/)).toBeInTheDocument();
  });
});
