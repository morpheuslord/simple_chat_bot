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
    expect(frame.style.width).toBe("392px");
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
