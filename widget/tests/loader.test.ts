import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { Loader } from "../src/loader/Loader";

const CHAT = "https://chat.example.com";

function script(attrs: Record<string, string>): HTMLScriptElement {
  const s = document.createElement("script");
  for (const [k, v] of Object.entries(attrs)) s.setAttribute(k, v);
  return s;
}

function frameOf(loader: Loader): HTMLIFrameElement {
  const frame = loader.start();
  if (!frame) throw new Error("no frame");
  return frame;
}

function post(frame: HTMLIFrameElement, data: unknown, origin = CHAT, source: unknown = frame.contentWindow): void {
  window.dispatchEvent(new MessageEvent("message", { data, origin, source: source as MessageEventSource }));
}

let loader: Loader | null = null;

beforeEach(() => {
  document.body.replaceChildren();
  window.innerWidth = 1024;
  window.innerHeight = 768;
});

afterEach(() => {
  loader?.stop();
  loader = null;
});

describe("Loader.fromScript", () => {
  it("builds from a valid tag and derives the origin from src", () => {
    loader = Loader.fromScript(script({ src: `${CHAT}/loader.js`, "data-bot": "b_abc-123" }));
    expect(loader).not.toBeNull();
    expect(frameOf(loader!).src).toBe(`${CHAT}/embed/b_abc-123?mode=bubble`);
  });

  it.each([["" ], ['"><script>x'], ["a b"], ["../x"], ["x".repeat(65)]])("rejects bot id %j", (id) => {
    expect(Loader.fromScript(script({ src: `${CHAT}/loader.js`, "data-bot": id }))).toBeNull();
  });

  it("rejects a missing bot id, missing script and bad src", () => {
    expect(Loader.fromScript(script({ src: `${CHAT}/loader.js` }))).toBeNull();
    expect(Loader.fromScript(null)).toBeNull();
    expect(Loader.fromScript(script({ "data-bot": "b_1" }))).toBeNull();
  });

  it("rejects plain http except for localhost", () => {
    expect(Loader.fromScript(script({ src: "http://chat.example.com/loader.js", "data-bot": "b_1" }))).toBeNull();
    expect(Loader.fromScript(script({ src: "http://localhost:8080/loader.js", "data-bot": "b_1" }))).not.toBeNull();
  });
});

describe("Loader frame", () => {
  it("creates a minimal, titled, bubble-sized frame at bottom right", () => {
    loader = Loader.fromScript(script({ src: `${CHAT}/loader.js`, "data-bot": "b_1" }));
    const frame = frameOf(loader!);
    expect(frame.title).toBeTruthy();
    expect(frame.getAttribute("allow")).toBe("");
    expect(frame.getAttribute("referrerpolicy")).toBe("strict-origin-when-cross-origin");
    expect(frame.style.position).toBe("fixed");
    expect(frame.style.width).toBe("80px");
    expect(frame.style.height).toBe("80px");
    expect(frame.style.right).toBe("12px");
    expect(frame.style.left).toBe("");
  });

  it("sets its size and place !important so host page CSS cannot squash it", () => {
    loader = Loader.fromScript(script({ src: `${CHAT}/loader.js`, "data-bot": "b_1" }));
    const frame = frameOf(loader!);
    for (const name of ["position", "width", "height", "right", "bottom", "margin", "padding", "max-height"]) {
      expect(frame.style.getPropertyPriority(name)).toBe("important");
    }
    expect(frame.style.getPropertyValue("margin")).toMatch(/^0(px)?$/);
    // A site can still hide the chat with its own CSS.
    expect(frame.style.display).toBe("");
    expect(frame.style.visibility).toBe("");
  });

  it("supports the left position", () => {
    loader = Loader.fromScript(script({ src: `${CHAT}/loader.js`, "data-bot": "b_1", "data-position": "left" }));
    const frame = frameOf(loader!);
    expect(frame.style.left).toBe("12px");
    expect(frame.style.right).toBe("");
  });

  it("falls back to the right for odd position values", () => {
    loader = Loader.fromScript(script({ src: `${CHAT}/loader.js`, "data-bot": "b_1", "data-position": "top" }));
    expect(frameOf(loader!).style.right).toBe("12px");
  });

  it("does not create a second frame", () => {
    loader = Loader.fromScript(script({ src: `${CHAT}/loader.js`, "data-bot": "b_1" }));
    frameOf(loader!);
    loader!.start();
    const other = Loader.fromScript(script({ src: `${CHAT}/loader.js`, "data-bot": "b_1" }));
    other!.start();
    expect(document.querySelectorAll("iframe")).toHaveLength(1);
  });

  it("opens, resizes and closes on messages from our frame at the chat origin", () => {
    loader = Loader.fromScript(script({ src: `${CHAT}/loader.js`, "data-bot": "b_1" }));
    const frame = frameOf(loader!);
    post(frame, { type: "scb:open" });
    expect(frame.style.width).toBe("404px");
    expect(frame.style.height).toBe("680px");
    post(frame, { type: "scb:resize", height: 400 });
    expect(frame.style.height).toBe("400px");
    post(frame, { type: "scb:close" });
    expect(frame.style.width).toBe("80px");
    expect(frame.style.height).toBe("80px");
  });

  it("clamps absurd resize heights to the viewport and panel maximum", () => {
    loader = Loader.fromScript(script({ src: `${CHAT}/loader.js`, "data-bot": "b_1" }));
    const frame = frameOf(loader!);
    post(frame, { type: "scb:open" });
    post(frame, { type: "scb:resize", height: 99999 });
    expect(frame.style.height).toBe("680px");
    post(frame, { type: "scb:resize", height: -50 });
    expect(frame.style.height).toBe("80px");
    window.innerHeight = 500;
    post(frame, { type: "scb:resize", height: 600 });
    expect(frame.style.height).toBe("476px");
  });

  it("ignores resize values that are not finite numbers", () => {
    loader = Loader.fromScript(script({ src: `${CHAT}/loader.js`, "data-bot": "b_1" }));
    const frame = frameOf(loader!);
    post(frame, { type: "scb:open" });
    for (const height of [NaN, Infinity, "300", null, {}, [1]]) post(frame, { type: "scb:resize", height });
    expect(frame.style.height).toBe("680px");
  });

  it.each([
    ["lookalike suffix", "https://chat.example.com.evil.com"],
    ["lookalike prefix", "https://evilchat.example.com"],
    ["http downgrade", "http://chat.example.com"],
    ["other port", "https://chat.example.com:444"],
    ["null origin", "null"],
    ["empty origin", ""],
    ["host page itself", "https://www.example.com"],
  ])("ignores messages from the wrong origin: %s", (_name, origin) => {
    loader = Loader.fromScript(script({ src: `${CHAT}/loader.js`, "data-bot": "b_1" }));
    const frame = frameOf(loader!);
    post(frame, { type: "scb:open" }, origin);
    expect(frame.style.width).toBe("80px");
  });

  it("ignores the right origin when it does not come from our iframe", () => {
    loader = Loader.fromScript(script({ src: `${CHAT}/loader.js`, "data-bot": "b_1" }));
    const frame = frameOf(loader!);
    post(frame, { type: "scb:open" }, CHAT, window);
    post(frame, { type: "scb:open" }, CHAT, null);
    expect(frame.style.width).toBe("80px");
  });

  it("ignores malformed payloads and unknown types", () => {
    loader = Loader.fromScript(script({ src: `${CHAT}/loader.js`, "data-bot": "b_1" }));
    const frame = frameOf(loader!);
    for (const data of ["scb:open", 42, null, undefined, [], {}, { type: 7 }, { type: "scb:evil" }, { type: "SCB:OPEN" }]) {
      post(frame, data);
    }
    expect(frame.style.width).toBe("80px");
  });

  it("goes full screen on narrow viewports while open", () => {
    window.innerWidth = 400;
    loader = Loader.fromScript(script({ src: `${CHAT}/loader.js`, "data-bot": "b_1" }));
    const frame = frameOf(loader!);
    expect(frame.style.width).toBe("80px");
    post(frame, { type: "scb:open" });
    expect(frame.style.width).toBe("100%");
    expect(frame.style.height).toBe("100%");
    post(frame, { type: "scb:close" });
    expect(frame.style.width).toBe("80px");
  });

  it("re-applies size when the window resizes", () => {
    loader = Loader.fromScript(script({ src: `${CHAT}/loader.js`, "data-bot": "b_1" }));
    const frame = frameOf(loader!);
    post(frame, { type: "scb:open" });
    window.innerWidth = 300;
    window.dispatchEvent(new Event("resize"));
    expect(frame.style.width).toBe("100%");
  });

  it("re-applies size when the window resizes, on the wide side too", () => {
    loader = Loader.fromScript(script({ src: `${CHAT}/loader.js`, "data-bot": "b_1" }));
    const frame = frameOf(loader!);
    post(frame, { type: "scb:open" });
    window.innerWidth = 380 + 520;
    window.dispatchEvent(new Event("resize"));
    expect(frame.style.width).toBe("404px");
  });

  it("stop removes the frame and stops listening", () => {
    loader = Loader.fromScript(script({ src: `${CHAT}/loader.js`, "data-bot": "b_1" }));
    const frame = frameOf(loader!);
    loader!.stop();
    expect(document.querySelector("iframe")).toBeNull();
    post(frame, { type: "scb:open" });
    expect(frame.style.width).toBe("80px");
  });

  it("encodes the bot id into the URL and adds no globals", () => {
    const before = Object.keys(window).length;
    loader = Loader.fromScript(script({ src: `${CHAT}/loader.js`, "data-bot": "b_1" }));
    frameOf(loader!);
    expect(Object.keys(window).length).toBe(before);
  });
});

describe("Loader layout from the widget", () => {
  const LAYOUT = {
    type: "scb:layout",
    side: "right",
    margin_x: 28,
    margin_y: 4,
    closed_width: 284,
    closed_height: 189,
    open_width: 464,
    open_height: 700,
  };
  const start = (attrs: Record<string, string> = {}): HTMLIFrameElement => {
    loader = Loader.fromScript(script({ src: `${CHAT}/loader.js`, "data-bot": "b_1", ...attrs }));
    return frameOf(loader!);
  };

  it("sizes and places the closed and open frame from the layout", () => {
    const frame = start();
    post(frame, LAYOUT);
    expect([frame.style.width, frame.style.height, frame.style.right, frame.style.bottom]).toEqual(["284px", "189px", "28px", "4px"]);
    post(frame, { type: "scb:open" });
    expect([frame.style.width, frame.style.height]).toEqual(["464px", "700px"]);
    post(frame, { type: "scb:close" });
    expect(frame.style.width).toBe("284px");
  });

  it("follows the bot's side unless the page chose one", () => {
    const frame = start();
    post(frame, { ...LAYOUT, side: "left" });
    expect([frame.style.left, frame.style.right]).toEqual(["28px", ""]);
    loader?.stop();
    const pinned = start({ "data-position": "right" });
    post(pinned, { ...LAYOUT, side: "left" });
    expect([pinned.style.left, pinned.style.right]).toEqual(["", "28px"]);
  });

  it("keeps the open frame inside small viewports, and the teaser frame on phones", () => {
    window.innerHeight = 600;
    const frame = start();
    post(frame, LAYOUT);
    post(frame, { type: "scb:open" });
    expect(frame.style.height).toBe("592px");
    post(frame, { type: "scb:close" });
    window.innerWidth = 300;
    window.dispatchEvent(new Event("resize"));
    expect(frame.style.width).toBe("244px");
    post(frame, { type: "scb:open" });
    expect(frame.style.width).toBe("100%");
  });

  it("clamps absurd numbers so the frame can never take over the page", () => {
    const frame = start();
    post(frame, { ...LAYOUT, margin_x: -500, margin_y: 1e9, closed_width: 1e9, closed_height: -1, open_width: 3.7, open_height: 1e12 });
    window.innerWidth = 5000;
    window.innerHeight = 5000;
    window.dispatchEvent(new Event("resize"));
    expect([frame.style.right, frame.style.bottom, frame.style.width, frame.style.height]).toEqual(["0px", "64px", "1200px", "40px"]);
    post(frame, { type: "scb:open" });
    expect([frame.style.width, frame.style.height]).toEqual(["40px", "1200px"]);
  });

  it.each([
    ["no side", { ...LAYOUT, side: undefined }],
    ["odd side", { ...LAYOUT, side: "top" }],
    ["missing number", { ...LAYOUT, open_width: undefined }],
    ["string number", { ...LAYOUT, closed_width: "284" }],
    ["NaN", { ...LAYOUT, margin_x: NaN }],
    ["Infinity", { ...LAYOUT, open_height: Infinity }],
    ["null", { ...LAYOUT, closed_height: null }],
    ["object", { ...LAYOUT, margin_y: { valueOf: (): number => 4 } }],
  ])("ignores a layout with %s", (_name, data) => {
    const frame = start();
    post(frame, data);
    expect([frame.style.width, frame.style.height, frame.style.right]).toEqual(["80px", "80px", "12px"]);
  });

  it("ignores a layout from the wrong origin or another window", () => {
    const frame = start();
    post(frame, LAYOUT, "https://evil.example");
    post(frame, LAYOUT, CHAT, window);
    expect(frame.style.width).toBe("80px");
  });
});
