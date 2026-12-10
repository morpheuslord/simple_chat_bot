import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import { CheckField, Empty, Field, FormSection, Modal, Segmented, SidePanelLayout, Stat, Stepper, Tabs, Toggle, type SegmentOption, type Step } from "./ui";

const STEPS: Step[] = [
  { title: "Basics", description: "Name and origins", state: "complete" },
  { title: "Persona", state: "error" },
  { title: "Look" },
  { title: "Limits" },
];

describe("Stepper", () => {
  it("marks the current, complete and error steps", () => {
    render(<Stepper steps={STEPS} current={2} onSelect={() => undefined} label="Bot setup" />);
    const nav = screen.getByRole("navigation", { name: "Bot setup" });
    const buttons = within(nav).getAllByRole("button");
    expect(buttons).toHaveLength(4);
    expect(buttons[2]).toHaveAttribute("aria-current", "step");
    expect(buttons[0]).toHaveTextContent("(complete)");
    expect(buttons[1]).toHaveTextContent("(needs attention)");
    expect(screen.getByText("Name and origins")).toBeInTheDocument();
    // Only the current step is in the tab order.
    expect(buttons.map((b) => b.tabIndex)).toEqual([-1, -1, 0, -1]);
  });

  it("calls onSelect on click, Enter and Space, and moves focus with arrows, Home and End", async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    render(<Stepper steps={STEPS} current={0} onSelect={onSelect} />);
    const buttons = screen.getAllByRole("button");
    await user.click(buttons[3]!);
    expect(onSelect).toHaveBeenLastCalledWith(3);

    buttons[0]!.focus();
    await user.keyboard("{ArrowDown}");
    expect(buttons[1]).toHaveFocus();
    await user.keyboard("{ArrowRight}");
    expect(buttons[2]).toHaveFocus();
    await user.keyboard("{End}");
    expect(buttons[3]).toHaveFocus();
    await user.keyboard("{ArrowDown}"); // wraps
    expect(buttons[0]).toHaveFocus();
    await user.keyboard("{ArrowUp}");
    expect(buttons[3]).toHaveFocus();
    await user.keyboard("{Home}");
    expect(buttons[0]).toHaveFocus();
    // Arrows only move focus; choosing a step is a deliberate Enter or Space.
    expect(onSelect).toHaveBeenCalledTimes(1);
    await user.keyboard("{ArrowDown}{Enter}");
    expect(onSelect).toHaveBeenLastCalledWith(1);
    await user.keyboard("{ArrowDown} ");
    expect(onSelect).toHaveBeenLastCalledWith(2);
  });

  it("renders nothing for no steps", () => {
    const { container } = render(<Stepper steps={[]} current={0} onSelect={() => undefined} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("handles a single step and keys that go nowhere", async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    render(<Stepper steps={[{ title: "Only" }]} current={0} onSelect={onSelect} />);
    const only = screen.getByRole("button", { name: /Only/ });
    only.focus();
    await user.keyboard("{ArrowDown}{ArrowUp}{Home}{End}{PageDown}a");
    expect(only).toHaveFocus();
    expect(onSelect).not.toHaveBeenCalled();
  });

  it.each([
    [-5, 0],
    [99, 3],
    [Number.NaN, 0],
    [Number.POSITIVE_INFINITY, 0],
    [1.9, 1],
  ])("clamps an out-of-range current step (%s -> %s)", (current, expected) => {
    render(<Stepper steps={STEPS} current={current} onSelect={() => undefined} />);
    const buttons = screen.getAllByRole("button");
    expect(buttons.filter((b) => b.getAttribute("aria-current") === "step")).toEqual([buttons[expected]]);
  });

  it("is read-only without onSelect", () => {
    render(<Stepper steps={STEPS} current={1} orientation="horizontal" />);
    expect(screen.queryAllByRole("button")).toHaveLength(0);
    expect(screen.getByText("Persona").closest("[aria-current]")).toHaveAttribute("aria-current", "step");
  });

  it("shows hostile step titles as text", () => {
    const evil = "<img src=x onerror=alert(1)>";
    const { container } = render(<Stepper steps={[{ title: evil, description: evil }]} current={0} />);
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getAllByText(evil)).toHaveLength(2);
  });
});

function SegmentedHarness({ options, initial, onChange }: { options: SegmentOption<string>[]; initial: string; onChange?: (v: string) => void }) {
  const [value, setValue] = useState(initial);
  return (
    <Segmented
      label="Range"
      options={options}
      value={value}
      onChange={(v) => {
        setValue(v);
        onChange?.(v);
      }}
    />
  );
}
const RANGES: SegmentOption<string>[] = [
  { value: "24h", label: "24 hours" },
  { value: "7d", label: "7 days" },
  { value: "30d", label: "30 days", disabled: true },
  { value: "90d", label: "90 days" },
];

describe("Segmented", () => {
  it("is a radio group with one checked option", () => {
    render(<SegmentedHarness options={RANGES} initial="7d" />);
    const group = screen.getByRole("radiogroup", { name: "Range" });
    const radios = within(group).getAllByRole("radio");
    expect(radios.map((r) => r.getAttribute("aria-checked"))).toEqual(["false", "true", "false", "false"]);
    expect(radios.map((r) => r.tabIndex)).toEqual([-1, 0, -1, -1]);
    expect(radios[2]).toBeDisabled();
  });

  it("moves the choice with arrows, skipping disabled options and wrapping", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<SegmentedHarness options={RANGES} initial="7d" onChange={onChange} />);
    const radios = screen.getAllByRole("radio");
    radios[1]!.focus();
    await user.keyboard("{ArrowRight}");
    expect(onChange).toHaveBeenLastCalledWith("90d"); // 30d is disabled
    expect(radios[3]).toHaveFocus();
    await user.keyboard("{ArrowRight}");
    expect(onChange).toHaveBeenLastCalledWith("24h");
    await user.keyboard("{ArrowLeft}");
    expect(onChange).toHaveBeenLastCalledWith("90d");
    await user.keyboard("{Home}");
    expect(onChange).toHaveBeenLastCalledWith("24h");
    await user.keyboard("{End}");
    expect(onChange).toHaveBeenLastCalledWith("90d");
    expect(screen.getByRole("radio", { name: "90 days" })).toHaveAttribute("aria-checked", "true");
  });

  it("does not report a click on the option that is already chosen", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<SegmentedHarness options={RANGES} initial="24h" onChange={onChange} />);
    await user.click(screen.getByRole("radio", { name: "24 hours" }));
    expect(onChange).not.toHaveBeenCalled();
    await user.click(screen.getByRole("radio", { name: "30 days" }));
    expect(onChange).not.toHaveBeenCalled();
    await user.click(screen.getByRole("radio", { name: "7 days" }));
    expect(onChange).toHaveBeenCalledWith("7d");
  });

  it("keeps a tab stop when the value matches nothing or a disabled option", () => {
    const { unmount } = render(<SegmentedHarness options={RANGES} initial="nonsense" />);
    expect(screen.getAllByRole("radio").map((r) => r.tabIndex)).toEqual([0, -1, -1, -1]);
    unmount();
    render(<SegmentedHarness options={RANGES} initial="30d" />);
    expect(screen.getAllByRole("radio").map((r) => r.tabIndex)).toEqual([0, -1, -1, -1]);
  });

  it("renders nothing without options and survives every option being disabled", async () => {
    const user = userEvent.setup();
    const { container, unmount } = render(<SegmentedHarness options={[]} initial="" />);
    expect(container).toBeEmptyDOMElement();
    unmount();
    const onChange = vi.fn();
    render(<SegmentedHarness options={[{ value: "a", label: "A", disabled: true }]} initial="a" onChange={onChange} />);
    await user.keyboard("{Tab}{ArrowRight}");
    expect(onChange).not.toHaveBeenCalled();
  });

  it("can be labelled by a visible Field label", () => {
    render(
      <Field label="Answer mode">
        {({ labelId }) => <Segmented labelledBy={labelId} options={RANGES} value="24h" onChange={() => undefined} />}
      </Field>,
    );
    expect(screen.getByRole("radiogroup", { name: "Answer mode" })).toBeInTheDocument();
  });
});

describe("Toggle and CheckField", () => {
  function ToggleHarness({ disabled }: { disabled?: boolean }) {
    const [on, setOn] = useState(false);
    return <Toggle label="Enabled" hint="Visitors can chat with this bot." checked={on} onChange={setOn} disabled={disabled} />;
  }

  it("is a switch that Space and clicks flip", async () => {
    const user = userEvent.setup();
    render(<ToggleHarness />);
    const sw = screen.getByRole("switch", { name: "Enabled" });
    expect(sw).not.toBeChecked();
    expect(sw).toHaveAccessibleDescription("Visitors can chat with this bot.");
    await user.click(sw);
    expect(sw).toBeChecked();
    sw.focus();
    await user.keyboard(" ");
    expect(sw).not.toBeChecked();
    await user.click(screen.getByText("Enabled")); // the label text is a target too
    expect(sw).toBeChecked();
  });

  it("ignores input while disabled", async () => {
    const user = userEvent.setup();
    render(<ToggleHarness disabled />);
    const sw = screen.getByRole("switch");
    await user.click(sw);
    expect(sw).not.toBeChecked();
  });

  it("stays a plain checkbox by default", () => {
    render(<CheckField label="Include test runs" checked onChange={() => undefined} />);
    expect(screen.getByRole("checkbox", { name: "Include test runs" })).toBeChecked();
    expect(screen.queryByRole("switch")).toBeNull();
  });
});

describe("Field and FormSection", () => {
  it("wires the label, hint and error to the control", () => {
    const { rerender } = render(<Field label="Name" hint="Shown to visitors">{({ id, describedBy }) => <input id={id} aria-describedby={describedBy} />}</Field>);
    expect(screen.getByLabelText("Name")).toHaveAccessibleDescription("Shown to visitors");
    rerender(<Field label="Name" hint="Shown to visitors" error="Required">{({ id, describedBy }) => <input id={id} aria-describedby={describedBy} />}</Field>);
    expect(screen.getByLabelText("Name")).toHaveAccessibleDescription("Required");
    expect(screen.queryByText("Shown to visitors")).toBeNull();
  });

  it("gives each section a labelled region with its description and actions", () => {
    render(
      <>
        <FormSection title="Persona" description="How the bot talks." actions={<button>Reset</button>}>
          <input aria-label="Tone" />
        </FormSection>
        <FormSection title="Limits">
          <input aria-label="Cap" />
        </FormSection>
      </>,
    );
    const persona = screen.getByRole("region", { name: "Persona" });
    expect(within(persona).getByText("How the bot talks.")).toBeInTheDocument();
    expect(within(persona).getByRole("button", { name: "Reset" })).toBeInTheDocument();
    expect(within(persona).getByLabelText("Tone")).toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: "Limits" })).queryByRole("button")).toBeNull();
  });
});

describe("SidePanelLayout", () => {
  it("puts the panel in a labelled complementary landmark after the main content", () => {
    render(
      <SidePanelLayout aside={<p>Preview here</p>} asideLabel="Widget preview">
        <p>Form here</p>
      </SidePanelLayout>,
    );
    const aside = screen.getByRole("complementary", { name: "Widget preview" });
    expect(aside).toHaveTextContent("Preview here");
    expect(screen.getByText("Form here").compareDocumentPosition(aside) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});

describe("Tabs", () => {
  it("activates tabs with arrow keys and keeps one tab stop", async () => {
    const user = userEvent.setup();
    function Harness() {
      const [tab, setTab] = useState<"a" | "b" | "c">("a");
      return <Tabs active={tab} onChange={setTab} tabs={[{ key: "a", label: "Active" }, { key: "b", label: "Past" }, { key: "c", label: "Review" }]} />;
    }
    render(<Harness />);
    const tabs = screen.getAllByRole("tab");
    expect(tabs.map((t) => t.tabIndex)).toEqual([0, -1, -1]);
    tabs[0]!.focus();
    await user.keyboard("{ArrowLeft}");
    expect(screen.getByRole("tab", { name: "Review" })).toHaveAttribute("aria-selected", "true");
    expect(tabs[2]).toHaveFocus();
    await user.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: "Active" })).toHaveAttribute("aria-selected", "true");
  });
});

describe("Modal", () => {
  it("is named by its title, traps Tab, closes on Escape and returns focus", async () => {
    const user = userEvent.setup();
    function Harness() {
      const [open, setOpen] = useState(false);
      return (
        <>
          <button onClick={() => setOpen(true)}>Open</button>
          {open && (
            <Modal title="Add provider" onClose={() => setOpen(false)} footer={<button>Save</button>}>
              <input aria-label="Name" />
            </Modal>
          )}
        </>
      );
    }
    render(<Harness />);
    const opener = screen.getByRole("button", { name: "Open" });
    await user.click(opener);
    const dialog = screen.getByRole("dialog", { name: "Add provider" });
    expect(dialog).toHaveFocus();
    expect(document.body.style.overflow).toBe("hidden");
    await user.tab();
    expect(screen.getByRole("button", { name: "Close" })).toHaveFocus();
    await user.tab();
    expect(screen.getByLabelText("Name")).toHaveFocus();
    await user.tab();
    expect(screen.getByRole("button", { name: "Save" })).toHaveFocus();
    await user.tab(); // wraps back to the first control instead of leaving the dialog
    expect(screen.getByRole("button", { name: "Close" })).toHaveFocus();
    await user.tab({ shift: true });
    expect(screen.getByRole("button", { name: "Save" })).toHaveFocus();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(opener).toHaveFocus();
    expect(document.body.style.overflow).toBe("");
  });

  it("does not steal focus back when the parent re-renders with a new onClose", async () => {
    const user = userEvent.setup();
    function Harness() {
      const [n, setN] = useState(0);
      return (
        <Modal title="Edit" onClose={() => setN(0)}>
          <button onClick={() => setN(n + 1)}>Bump {n}</button>
        </Modal>
      );
    }
    render(<Harness />);
    await user.click(screen.getByRole("button", { name: "Bump 0" }));
    await user.click(screen.getByRole("button", { name: "Bump 1" }));
    expect(screen.getByRole("button", { name: "Bump 2" })).toHaveFocus();
  });
});

describe("Stat and Empty", () => {
  it("reads label before value and carries its tone", () => {
    render(<Stat label="Blocked" value="1,204" tone="bad" hint="last 24 hours" />);
    const stat = screen.getByText("Blocked").parentElement!;
    expect(stat).toHaveAttribute("data-tone", "bad");
    expect(stat).toHaveTextContent(/^Blocked1,204last 24 hours$/);
  });

  it("offers an optional next step", () => {
    const { rerender } = render(<Empty>No bots yet.</Empty>);
    expect(screen.queryByRole("button")).toBeNull();
    rerender(<Empty action={<button>Create a bot</button>}>No bots yet.</Empty>);
    expect(screen.getByRole("button", { name: "Create a bot" })).toBeInTheDocument();
  });
});
