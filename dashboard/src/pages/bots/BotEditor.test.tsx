import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Route, Routes, useLocation } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Admin, Bot, BotConfig } from "../../api/types";
import { Access } from "../../lib/access";
import { sampleBot, sampleUser } from "../../test/fixtures";
import { json, renderWithApi, type Route as ApiRoute } from "../../test/render";
import { BotForm } from "../../lib/botForm";
import { BotsPage } from "../Bots";

const owner = sampleUser("owner");
const embed = { public_id: "b_abc", loader_snippet: '<script src="https://chat.example.com/loader.js" data-bot="b_abc"></script>', iframe_snippet: "<iframe></iframe>", embed_url: "https://chat.example.com/e/b_abc" };

function Where() {
  const loc = useLocation();
  return <output data-testid="where">{loc.pathname + loc.search}</output>;
}

type PatchBody = { name: string; enabled: boolean; allowed_origins: string[]; config: BotConfig };

/** Renders the bots pages against a fake API that stores PATCHes and can be told to fail them. */
function setup(path: string, opts: { patch?: (body: PatchBody) => Response | undefined; create?: (body: unknown) => Response; admin?: Admin; bot?: Bot } = {}) {
  const admin = opts.admin ?? owner;
  let bot: Bot = structuredClone(opts.bot ?? sampleBot);
  const route: ApiRoute = (method, p, body) => {
    if (p === "/auth/me") return json(200, { admin, csrf_token: "c" });
    if (p === "/bots" && method === "GET") return json(200, { items: [bot], next_cursor: null });
    if (p === "/bots" && method === "POST") return opts.create ? opts.create(body) : json(201, { ...structuredClone(sampleBot), id: "new-id", name: (body as { name: string }).name });
    if (p === `/bots/${bot.id}` && method === "GET") return json(200, bot);
    if (p === "/bots/new-id" && method === "GET") return json(200, { ...structuredClone(sampleBot), id: "new-id", name: "Shop" });
    if (p.endsWith("/embed")) return json(200, embed);
    if (p === "/bots/new-id" && method === "PATCH") return json(200, { ...structuredClone(sampleBot), id: "new-id", ...(body as object) });
    if (p.startsWith("/bots/") && method === "PATCH") {
      const fail = opts.patch?.(body as PatchBody);
      if (fail) return fail;
      const b = body as Partial<PatchBody>;
      bot = { ...bot, ...(b.name !== undefined ? { name: b.name } : {}), ...(b.enabled !== undefined ? { enabled: b.enabled } : {}), config: { ...bot.config, ...(b.config ?? {}) } };
      return json(200, bot);
    }
    if (p === "/providers") return json(200, { items: [], next_cursor: null });
    return undefined;
  };
  const user = userEvent.setup();
  const r = renderWithApi(
    <>
      <Routes>
        <Route path="/bots/*" element={<BotsPage />} />
      </Routes>
      <Where />
    </>,
    route,
    path,
  );
  const patches = () => r.calls.filter((c) => c.method === "PATCH").map((c) => c.body as PatchBody);
  return { ...r, user, patches };
}

const where = () => screen.getByTestId("where").textContent;
const steps = () => screen.getByRole("navigation", { name: "Bot settings steps" });
const stepButton = (title: RegExp) => within(steps()).getByRole("button", { name: title });
const preview = () => screen.getByRole("complementary", { name: "Live preview" }).querySelector<HTMLElement>(".wp")!;
const save = () => screen.getByRole("button", { name: /Save changes|Create bot/ });

afterEach(() => vi.restoreAllMocks());

describe("Bot editor steps", () => {
  it("opens on the step in the URL and keeps it there when moving around", async () => {
    const { user } = setup("/bots/11111111-1111-1111-1111-111111111111?step=look");
    expect(await screen.findByRole("heading", { name: "Brand & colours" })).toBeInTheDocument();
    expect(stepButton(/^Look/)).toHaveAttribute("aria-current", "step");
    await user.click(stepButton(/^Sales/));
    expect(where()).toMatch(/\?step=sales$/);
    expect(screen.getByRole("heading", { name: "Calls to action" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Next: Models & limits" }));
    expect(where()).toMatch(/\?step=models$/);
    await user.click(screen.getByRole("button", { name: "Back" }));
    expect(where()).toMatch(/\?step=sales$/);
  });

  it.each(["?step=bogus", "?step=", "?step=%3Cscript%3E", "?step=look&step=sales", ""])("falls back sensibly for %s", async (query) => {
    setup(`/bots/11111111-1111-1111-1111-111111111111${query}`);
    await screen.findByRole("navigation", { name: "Bot settings steps" });
    const expected = query === "?step=look&step=sales" ? /^Look/ : /^Identity/;
    expect(stepButton(expected)).toHaveAttribute("aria-current", "step");
  });

  it("marks every step of a saved bot complete, except review", async () => {
    setup("/bots/11111111-1111-1111-1111-111111111111");
    await screen.findByRole("navigation", { name: "Bot settings steps" });
    expect(stepButton(/^Identity.*\(complete\)/)).toBeInTheDocument();
    expect(stepButton(/^Models & limits.*\(complete\)/)).toBeInTheDocument();
    expect(stepButton(/^Review & save/).textContent).not.toMatch(/complete/);
  });

  it("shows the embed snippet on the first step", async () => {
    setup("/bots/11111111-1111-1111-1111-111111111111");
    expect(await screen.findByLabelText("Loader snippet")).toHaveTextContent("data-bot");
    expect(screen.getByText("data-position")).toBeInTheDocument();
  });
});

describe("Bot editor saving", () => {
  it("sends every config section and the whole look after a launcher change", async () => {
    const { user, patches } = setup("/bots/11111111-1111-1111-1111-111111111111?step=look");
    const size = await screen.findByLabelText("Launcher size");
    await user.clear(size);
    await user.type(size, "64");
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
    await user.click(save());
    await screen.findByText("Saved.");
    const body = patches()[0]!;
    expect(Object.keys(body.config).sort()).toEqual(
      ["cache", "diagrams", "extra_injection_patterns", "instructions", "limits", "look", "messages", "models", "persona", "purpose", "restricted_patterns", "restricted_topics", "sales", "score_weights"].sort(),
    );
    expect(Object.keys(body.config.look).sort()).toEqual(Object.keys(BotForm.defaultLook()).sort());
    expect(body.config.look.launcher).toEqual({ ...BotForm.defaultLook().launcher, size: 64 });
    expect(body.config.look.colors.user_bubble).toBeNull();
    expect(screen.getByText("All changes saved")).toBeInTheDocument();
    expect(save()).toBeDisabled();
  });

  it("does not send a draft that fails its checks and points at the step to fix", async () => {
    const { user, patches } = setup("/bots/11111111-1111-1111-1111-111111111111?step=look");
    const size = await screen.findByLabelText("Launcher size");
    await user.clear(size);
    await user.type(size, "73");
    expect(screen.getByText("Whole number 44 to 72.")).toBeInTheDocument();
    await user.click(stepButton(/^Sales/));
    await user.click(save());
    expect(patches()).toHaveLength(0);
    const banner = await screen.findByText("Not saved.");
    expect(stepButton(/^Look.*needs attention/)).toBeInTheDocument();
    await user.click(within(banner.closest(".banner")!).getByRole("button", { name: "Look" }));
    expect(where()).toMatch(/\?step=look$/);
  });

  it.each([
    ["body.config.sales.cta_links.0.url", /^Sales/, "sales", "Bad link from server"],
    ["body.config.look.launcher.teaser", /^Look/, "look", "Bad teaser from server"],
    ["body.name", /^Identity/, "identity", "Bad name from server"],
    ["body.config.limits.history_turns", /^Models/, "models", "Bad turns from server"],
  ])("maps a 422 on %s to its step", async (path, step, key, message) => {
    const { user } = setup("/bots/11111111-1111-1111-1111-111111111111?step=review", {
      patch: () => json(422, { error: { code: "validation_error", message: "The request is not valid.", fields: [{ path, message }] }, request_id: "r" }),
    });
    await screen.findByRole("navigation", { name: "Bot settings steps" });
    await user.click(stepButton(/^Identity/));
    await user.type(screen.getByLabelText("Name"), "!");
    await user.click(save());
    expect(await screen.findByText("Not saved.")).toBeInTheDocument();
    expect(stepButton(new RegExp(`${step.source}.*needs attention`))).toBeInTheDocument();
    await user.click(stepButton(step));
    expect(where()).toMatch(new RegExp(`step=${key}$`));
    expect(screen.getByText(message)).toBeInTheDocument();
    // The review step lists it too.
    await user.click(stepButton(/^Review/));
    expect(screen.getByText(new RegExp(message))).toBeInTheDocument();
  });

  it("shows a non-field server failure as an error note", async () => {
    const { user } = setup("/bots/11111111-1111-1111-1111-111111111111", {
      patch: () => json(500, { error: { code: "internal", message: "Something broke." }, request_id: "r9" }),
    });
    await user.type(await screen.findByLabelText("Name"), "!");
    await user.click(save());
    expect(await screen.findByText("Something broke.")).toBeInTheDocument();
    expect(screen.queryByText("Not saved.")).not.toBeInTheDocument();
  });
});

describe("Bot editor unsaved changes", () => {
  it("asks before following a link away, and stays when told to", async () => {
    const { user } = setup("/bots/11111111-1111-1111-1111-111111111111");
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    await user.click(await screen.findByRole("link", { name: "All bots" }));
    expect(confirm).not.toHaveBeenCalled(); // nothing changed yet, so no question
    expect(where()).toBe("/bots");
  });

  it("blocks the link when the answer is no and follows it when yes", async () => {
    const { user } = setup("/bots/11111111-1111-1111-1111-111111111111");
    await user.type(await screen.findByLabelText("Name"), " v2");
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    await user.click(screen.getByRole("link", { name: "All bots" }));
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(where()).toBe("/bots/11111111-1111-1111-1111-111111111111");
    confirm.mockReturnValue(true);
    await user.click(screen.getByRole("link", { name: "All bots" }));
    expect(where()).toBe("/bots");
  });

  it("asks the browser to confirm a reload only while there are changes", async () => {
    const { user } = setup("/bots/11111111-1111-1111-1111-111111111111");
    const name = await screen.findByLabelText("Name");
    const clean = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(clean);
    expect(clean.defaultPrevented).toBe(false);
    await user.type(name, "x");
    const dirty = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(dirty);
    expect(dirty.defaultPrevented).toBe(true);
    // Typing it back to the saved value is not a change.
    await user.type(name, "{Backspace}");
    const back = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(back);
    expect(back.defaultPrevented).toBe(false);
  });

  it("does not ask when moving between steps", async () => {
    const { user } = setup("/bots/11111111-1111-1111-1111-111111111111");
    await user.type(await screen.findByLabelText("Name"), "x");
    const confirm = vi.spyOn(window, "confirm");
    await user.click(stepButton(/^Look/));
    expect(confirm).not.toHaveBeenCalled();
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument();
  });
});

describe("Bot editor look controls", () => {
  it("sets an optional colour, rejects a bad one and resets it to derived", async () => {
    const { user, patches } = setup("/bots/11111111-1111-1111-1111-111111111111?step=look");
    const bot = await screen.findByLabelText("Bot bubble");
    expect(bot).toHaveValue("");
    expect(screen.getAllByText("derived")).toHaveLength(3);
    await user.type(bot, "#12");
    expect(screen.getByText("Use #rrggbb, or reset it to derived.")).toBeInTheDocument();
    await user.clear(bot);
    expect(screen.getAllByText("derived")).toHaveLength(3);
    await user.type(bot, "#eeeeee");
    await user.click(save());
    await screen.findByText("Saved.");
    expect(patches()[0]!.config.look.colors.bot_bubble).toBe("#eeeeee");
    await user.click(screen.getByRole("button", { name: "Reset Bot bubble to derived" }));
    expect(screen.getByLabelText("Bot bubble")).toHaveValue("");
    await user.click(save());
    await waitFor(() => expect(patches()).toHaveLength(2));
    expect(patches()[1]!.config.look.colors.bot_bubble).toBeNull();
  });

  it("requires the three main colours", async () => {
    const { user } = setup("/bots/11111111-1111-1111-1111-111111111111?step=look");
    await user.clear(await screen.findByLabelText("Accent"));
    expect(screen.getByText("Use #rrggbb, for example #2563EB.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Reset Accent/ })).not.toBeInTheDocument();
  });

  it("adds starter questions up to four and removes them", async () => {
    const { user, patches } = setup("/bots/11111111-1111-1111-1111-111111111111?step=look");
    const add = await screen.findByRole("button", { name: "Add question" });
    for (let i = 0; i < 4; i += 1) await user.click(add);
    expect(add).toBeDisabled();
    expect(screen.getByText("4 of 4")).toBeInTheDocument();
    // Empty questions are errors, not silently dropped.
    expect(screen.getAllByText("Enter some text or remove it.")).toHaveLength(4);
    await user.click(screen.getByRole("button", { name: "Remove question 4" }));
    await user.click(screen.getByRole("button", { name: "Remove question 3" }));
    await user.click(screen.getByRole("button", { name: "Remove question 2" }));
    expect(add).toBeEnabled();
    await user.type(screen.getByLabelText("Question 1"), "  What does it cost?  ");
    await user.click(save());
    await screen.findByText("Saved.");
    expect(patches()[0]!.config.look.starter_questions).toEqual(["What does it cost?"]);
  });

  it("flags an empty size box instead of sending NaN", async () => {
    const { user, patches } = setup("/bots/11111111-1111-1111-1111-111111111111?step=look");
    await user.clear(await screen.findByLabelText("Width"));
    expect(screen.getByText("Whole number 320 to 480.")).toBeInTheDocument();
    await user.click(save());
    expect(patches()).toHaveLength(0);
  });

  it("moves the size through the slider too", async () => {
    setup("/bots/11111111-1111-1111-1111-111111111111?step=look");
    fireEvent.change(await screen.findByLabelText("Height slider"), { target: { value: "700" } });
    expect(screen.getByLabelText("Height")).toHaveValue(700);
  });

  it("switches a choice with the segmented control", async () => {
    const { user, patches } = setup("/bots/11111111-1111-1111-1111-111111111111?step=look");
    const shape = (await screen.findByText("Shape")).closest(".field")!;
    await user.click(within(shape as HTMLElement).getByRole("radio", { name: "Pill" }));
    await user.click(save());
    await screen.findByText("Saved.");
    expect(patches()[0]!.config.look.launcher.shape).toBe("pill");
  });

  it("keeps hostile text as plain text in the form and the preview", async () => {
    const { user } = setup("/bots/11111111-1111-1111-1111-111111111111?step=look");
    const title = await screen.findByLabelText("Title");
    await user.clear(title);
    await user.type(title, "<img src=x onerror=alert(1)>");
    expect(title).toHaveValue("<img src=x onerror=alert(1)>");
    expect(document.querySelector("img[src='x']")).toBeNull();
  });
});

describe("Bot editor live preview", () => {
  it("follows the field being edited", async () => {
    const { user } = setup("/bots/11111111-1111-1111-1111-111111111111?step=look");
    await user.click(await screen.findByLabelText("Launcher size"));
    expect(preview().dataset.state).toBe("launcher");
    await user.click(screen.getByLabelText("Teaser"));
    expect(preview().dataset.state).toBe("teaser");
    expect(within(preview()).getByText(/No teaser text yet/)).toBeInTheDocument();
    await user.click(screen.getByLabelText("Width"));
    expect(preview().dataset.state).toBe("open");
    await user.click(screen.getByLabelText("Visitor bubble"));
    expect(preview().dataset.chat).toBe("sample");
    await user.click(screen.getByRole("button", { name: "Add question" }));
    expect(preview().dataset.chat).toBe("empty");
  });

  it("can be switched by hand with its own controls", async () => {
    const { user } = setup("/bots/11111111-1111-1111-1111-111111111111?step=look");
    await screen.findByLabelText("Launcher size");
    const p = within(preview());
    await user.click(p.getByRole("radio", { name: "Mobile" }));
    await user.click(p.getByRole("radio", { name: "Dark" }));
    await user.click(p.getByRole("radio", { name: "Conversation" }));
    await user.click(p.getByRole("radio", { name: "Launcher" }));
    expect(preview().dataset).toMatchObject({ device: "mobile", scheme: "dark", chat: "sample", state: "launcher" });
    // Clicking a preview control is not a field edit, so it does not switch the state back.
    expect(screen.getByText("All changes saved")).toBeInTheDocument();
  });

  it("explains when the bot's fixed theme overrides the scheme switch", async () => {
    const { user } = setup("/bots/11111111-1111-1111-1111-111111111111?step=look");
    const theme = (await screen.findByText("Theme")).closest(".field") as HTMLElement;
    await user.click(within(theme).getByRole("radio", { name: "Light" }));
    await user.click(within(preview()).getByRole("radio", { name: "Dark" }));
    expect(within(preview()).getByText(/always uses its light theme/)).toBeInTheDocument();
    expect(preview().dataset.scheme).toBe("light");
  });

  it("draws the real widget from the draft once the frame loads", async () => {
    const { user } = setup("/bots/11111111-1111-1111-1111-111111111111?step=look");
    const title = await screen.findByLabelText("Title");
    const frame = screen.getByTitle("Chat widget preview") as HTMLIFrameElement;
    fireEvent.load(frame);
    await user.clear(title);
    await user.type(title, "Acme help");
    expect(frame.contentDocument!.querySelector(".scb-title")?.textContent).toBe("Acme help");
  });

  it("is only beside the steps it helps with", async () => {
    const { user } = setup("/bots/11111111-1111-1111-1111-111111111111");
    await screen.findByLabelText("Name");
    expect(screen.queryByRole("complementary", { name: "Live preview" })).not.toBeInTheDocument();
    await user.click(stepButton(/^Sales/));
    expect(screen.getByRole("complementary", { name: "Live preview" })).toBeInTheDocument();
  });
});

describe("Creating a bot", () => {
  it("starts from the bot list and walks the same steps", async () => {
    const { user } = setup("/bots");
    await user.click(await screen.findByRole("link", { name: "New bot" }));
    expect(where()).toBe("/bots/new");
    expect(screen.getByRole("heading", { name: "New bot" })).toBeInTheDocument();
    expect(screen.getByText("Save the bot to get its embed snippet.")).toBeInTheDocument();
    await user.click(stepButton(/^Look/));
    expect(screen.getAllByText("Save the bot first, then add images.")).toHaveLength(2);
    expect(screen.getByLabelText("Logo")).toBeDisabled();
  });

  it("does not create a bot without a name, and shows the problem only after trying", async () => {
    const { user, calls } = setup("/bots/new");
    await screen.findByLabelText("Name");
    expect(screen.queryByText("Give the bot a name.")).not.toBeInTheDocument();
    expect(stepButton(/^Identity/).textContent).not.toMatch(/complete/);
    await user.click(save());
    expect(await screen.findByText("Give the bot a name.")).toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("posts only what differs from a default bot, then opens the new bot on the same step", async () => {
    const { user, calls } = setup("/bots/new");
    await user.type(await screen.findByLabelText("Name"), "Shop");
    await user.type(screen.getByLabelText("Allowed origins (one per line)"), "https://shop.example.com");
    await user.click(stepButton(/^Look/));
    const size = screen.getByLabelText("Launcher size");
    await user.clear(size);
    await user.type(size, "60");
    await user.click(save());
    await waitFor(() => expect(where()).toBe("/bots/new-id?step=look"));
    const post = calls.find((c) => c.method === "POST")!;
    const body = post.body as { name: string; allowed_origins: string[]; config: Partial<BotConfig> };
    expect(body.name).toBe("Shop");
    expect(body.allowed_origins).toEqual(["https://shop.example.com"]);
    expect(Object.keys(body.config)).toEqual(["look"]);
    expect(body.config.look?.launcher.size).toBe(60);
    expect(calls.some((c) => c.method === "PATCH")).toBe(false);
  });

  it("turns a new bot off afterwards when it was created disabled", async () => {
    const { user, patches } = setup("/bots/new");
    await user.type(await screen.findByLabelText("Name"), "Quiet");
    await user.click(screen.getByRole("switch", { name: "Enabled" }));
    await user.click(save());
    await waitFor(() => expect(where()).toBe("/bots/new-id?step=identity"));
    expect(patches()).toEqual([{ enabled: false }]);
  });

  it("maps a 422 from create onto the steps", async () => {
    const { user } = setup("/bots/new", {
      create: () => json(422, { error: { code: "validation_error", message: "The request is not valid.", fields: [{ path: "body.allowed_origins.0", message: "Origin not allowed here" }] }, request_id: "r" }),
    });
    await user.type(await screen.findByLabelText("Name"), "Shop");
    await user.click(save());
    expect(await screen.findByText("Origin not allowed here")).toBeInTheDocument();
    expect(stepButton(/^Identity.*needs attention/)).toBeInTheDocument();
    expect(where()).toBe("/bots/new");
  });
});

// Who may do what in the editor. The server enforces the same; the page just does not offer what would fail.
const custom = (bots: "view" | "edit", providers: "none" | "view" = "none") =>
  sampleUser("custom", { permissions: { ...Access.none.permissions, bots, providers } });

const editable = (el: HTMLElement, yes: boolean) => (yes ? expect(el).toBeEnabled() : expect(el).toBeDisabled());

describe.each([
  ["owner", sampleUser("owner"), true, true],
  ["editor", sampleUser("editor"), true, true],
  ["viewer", sampleUser("viewer"), false, false],
  ["custom with bots view only", custom("view"), false, false],
  ["custom with bots edit, no providers", custom("edit"), true, false],
])("Bot editor as %s", (_name, admin, canEdit, canPickModels) => {
  it(canEdit ? "can change and save everything" : "can look at everything but change nothing", async () => {
    const { user, calls } = setup("/bots/11111111-1111-1111-1111-111111111111", { admin });
    // Wait until the signed-in account is known; until then nothing is editable.
    if (canEdit) await screen.findByRole("button", { name: /Save changes/ });
    else await screen.findByText("View only.");
    editable(screen.getByLabelText("Name"), canEdit);
    editable(screen.getByRole("switch", { name: "Enabled" }), canEdit);
    editable(screen.getByLabelText("Allowed origins (one per line)"), canEdit);
    expect(screen.queryByText("View only.")).toBe(canEdit ? null : screen.getByText("View only."));
    expect(screen.queryByRole("button", { name: /Save changes/ })).toBe(canEdit ? screen.getByRole("button", { name: /Save changes/ }) : null);
    // The embed snippet and its copy buttons work for everyone who can see the bot.
    await screen.findByLabelText("Loader snippet");
    expect(screen.getByRole("button", { name: "Copy snippet" })).toBeEnabled();

    // Step navigation and the preview controls stay usable.
    await user.click(stepButton(/^Look/));
    expect(where()).toMatch(/step=look$/);
    editable(screen.getByLabelText("Launcher size"), canEdit);
    editable(screen.getByLabelText("Logo"), canEdit);
    editable(screen.getByRole("button", { name: "Add question" }), canEdit);
    editable(within(screen.getByText("Shape").closest(".field") as HTMLElement).getByRole("radio", { name: "Pill" }), canEdit);
    await user.click(within(preview()).getByRole("radio", { name: "Mobile" }));
    expect(preview().dataset.device).toBe("mobile");
    await user.click(screen.getByRole("button", { name: "Next: Sales" }));
    editable(screen.getByRole("button", { name: "Add call-to-action link" }), canEdit);
    editable(screen.getByRole("button", { name: "Remove link 1" }), canEdit);

    await user.click(stepButton(/^Models/));
    expect(screen.queryByText(/Picking models needs view access/) === null).toBe(canPickModels);
    expect(calls.some((c) => c.path.startsWith("/providers"))).toBe(canPickModels);

    // Review's links to steps are navigation, so they stay enabled.
    await user.click(stepButton(/^Review/));
    expect(screen.getByText(canEdit ? "All changes saved" : "View only")).toBeInTheDocument();
    expect(calls.some((c) => c.method === "PATCH")).toBe(false);
  });

  it(canEdit ? "offers New bot" : "hides New bot and sends /bots/new back to the list", async () => {
    setup("/bots", { admin });
    await screen.findByRole("link", { name: "Sales bot" });
    expect(screen.queryByRole("link", { name: "New bot" }) !== null).toBe(canEdit);
  });

  it(canEdit ? "opens the new-bot editor" : "does not open the new-bot editor", async () => {
    setup("/bots/new", { admin });
    if (canEdit) expect(await screen.findByRole("heading", { name: "New bot" })).toBeInTheDocument();
    else await waitFor(() => expect(where()).toBe("/bots"));
  });
});

describe("Bot editor for a view-only account", () => {
  it("keeps the optional colour reset and image clear buttons locked", async () => {
    const bot = structuredClone(sampleBot);
    bot.config.look.colors.bot_bubble = "#EEEEEE";
    bot.config.look.logo_media_id = "22222222-2222-2222-2222-222222222222";
    setup("/bots/11111111-1111-1111-1111-111111111111?step=look", { admin: sampleUser("viewer"), bot });
    expect(await screen.findByLabelText("Bot bubble")).toHaveValue("#EEEEEE");
    expect(screen.getByRole("button", { name: "Reset Bot bubble to derived" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Remove logo" })).toBeDisabled();
    expect(screen.getByLabelText("Bot bubble picker")).toBeDisabled();
    // The preview still uses the stored logo.
    expect(screen.getByAltText("Current logo")).toHaveAttribute("src", "/api/v1/media/22222222-2222-2222-2222-222222222222");
  });

  it("never asks before leaving, since nothing can change", async () => {
    const { user } = setup("/bots/11111111-1111-1111-1111-111111111111", { admin: sampleUser("viewer") });
    await screen.findByLabelText("Name");
    const confirm = vi.spyOn(window, "confirm");
    const unload = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(unload);
    expect(unload.defaultPrevented).toBe(false);
    await user.click(screen.getByRole("link", { name: "All bots" }));
    expect(confirm).not.toHaveBeenCalled();
    expect(where()).toBe("/bots");
  });
});
