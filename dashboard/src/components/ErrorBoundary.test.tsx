import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ErrorBoundary, isStaleBundle, newErrorId } from "./ErrorBoundary";
import { BrandMark, OfflineBanner } from "./ui";

let broken = true;
function Flaky() {
  if (broken) throw new Error("boom <b>not bold</b>");
  return <p>Working again</p>;
}

describe("ErrorBoundary", () => {
  beforeEach(() => {
    broken = true;
    // React logs caught render errors; keep the test output readable.
    vi.spyOn(console, "error").mockImplementation(() => undefined);
  });
  afterEach(() => vi.restoreAllMocks());

  it("shows a recoverable screen with an error id instead of a blank page", async () => {
    const user = userEvent.setup();
    const reload = vi.fn();
    render(
      <ErrorBoundary reload={reload}>
        <Flaky />
      </ErrorBoundary>,
    );
    const alert = screen.getByRole("alert");
    expect(alert).toHaveAccessibleName("This page stopped working");
    // The error id matches the console log line, so a report can point at the stack trace.
    const id = screen.getByText(/^[0-9a-f]{6,10}$/i).textContent!;
    expect(console.error).toHaveBeenCalledWith(`[console] error id ${id}`, expect.any(Error), expect.anything());
    await user.click(screen.getByRole("button", { name: "Reload" }));
    expect(reload).toHaveBeenCalledTimes(1);

    broken = false;
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(screen.getByText("Working again")).toBeInTheDocument();
  });

  it("copies a short report with the error id", async () => {
    const user = userEvent.setup();
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    render(
      <ErrorBoundary>
        <Flaky />
      </ErrorBoundary>,
    );
    await user.click(screen.getByRole("button", { name: "Copy error id" }));
    expect(writeText).toHaveBeenCalledWith(expect.stringMatching(/^Error id: [0-9a-f]+\n/));
    expect(await screen.findByRole("button", { name: "Copied" })).toBeInTheDocument();
  });

  it("explains how to copy by hand when the clipboard is blocked", async () => {
    const user = userEvent.setup();
    Object.defineProperty(navigator, "clipboard", { value: { writeText: vi.fn(async () => Promise.reject(new Error("denied"))) }, configurable: true });
    render(
      <ErrorBoundary>
        <Flaky />
      </ErrorBoundary>,
    );
    await user.click(screen.getByRole("button", { name: "Copy error id" }));
    expect(await screen.findByText(/Copying is blocked in this browser/)).toBeInTheDocument();
  });

  it("clears a page crash when the reset key changes, such as a new route", () => {
    const { rerender } = render(
      <ErrorBoundary scope="page" resetKey="/bots">
        <Flaky />
      </ErrorBoundary>,
    );
    expect(screen.getByRole("alert")).toBeInTheDocument();
    broken = false;
    rerender(
      <ErrorBoundary scope="page" resetKey="/knowledge">
        <Flaky />
      </ErrorBoundary>,
    );
    expect(screen.getByText("Working again")).toBeInTheDocument();
  });

  it("asks for a reload when a newer build replaced a lazy chunk", () => {
    function Stale(): never {
      throw new TypeError("Failed to fetch dynamically imported module: /assets/Bots-abc.js");
    }
    render(
      <ErrorBoundary>
        <Stale />
      </ErrorBoundary>,
    );
    expect(screen.getByRole("heading", { name: "A newer version of the console is ready" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    expect(isStaleBundle(new Error("plain"))).toBe(false);
  });

  it("shows error text as text", () => {
    render(
      <ErrorBoundary>
        <Flaky />
      </ErrorBoundary>,
    );
    expect(document.querySelector("b")).toBeNull();
  });

  it("makes short hex ids", () => {
    expect(newErrorId()).toMatch(/^[0-9a-f]{6,10}$/);
  });
});

describe("OfflineBanner", () => {
  afterEach(() => vi.restoreAllMocks());

  it("appears when the browser goes offline and leaves when it is back", () => {
    const online = vi.spyOn(navigator, "onLine", "get").mockReturnValue(true);
    render(<OfflineBanner />);
    expect(screen.queryByText("You are offline.")).toBeNull();
    online.mockReturnValue(false);
    act(() => void window.dispatchEvent(new Event("offline")));
    expect(screen.getByRole("status")).toHaveTextContent("You are offline.");
    online.mockReturnValue(true);
    act(() => void window.dispatchEvent(new Event("online")));
    expect(screen.queryByText("You are offline.")).toBeNull();
  });
});

describe("BrandMark", () => {
  it("is the solid mark at small sizes and the outline mark with the footnote digit from 40px", () => {
    const { container, rerender } = render(<BrandMark size={28} />);
    const svg = () => container.querySelector("svg")!;
    expect(svg()).toHaveAttribute("data-variant", "solid");
    expect(svg()).toHaveAttribute("aria-hidden", "true");
    expect(svg().querySelectorAll("path")).toHaveLength(1);
    rerender(<BrandMark size={40} />);
    expect(svg()).toHaveAttribute("data-variant", "outline");
    expect(svg().querySelectorAll("path")).toHaveLength(3);
    expect(svg().querySelector("circle")).not.toBeNull();
    rerender(<BrandMark size={16} variant="outline" />);
    expect(svg()).toHaveAttribute("data-variant", "outline");
  });
});
