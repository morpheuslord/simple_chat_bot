import { describe, expect, it } from "vitest";
import { Network } from "./network";

describe("Network", () => {
  it.each(["1.2.3.4", "10.0.0.0/8", "192.168.1.0/24", "::1", "2001:db8::/32", "fe80::1/64", "2001:db8:0:0:0:0:0:1"])("accepts %s", (v) => {
    expect(Network.isNetwork(v)).toBe(true);
  });
  it.each(["", " ", "1.2.3", "1.2.3.256", "1.2.3.4/33", "1.2.3.4/", "1.2.3.4/8/8", "abc", "::g", ":::", "1::2::3", "1.2.3.4/-1", "2001:db8::/129", "1.2.3.4 or 1=1", "<script>"])("rejects %s", (v) => {
    expect(Network.isNetwork(v)).toBe(false);
  });
  it("flags networks that are too wide", () => {
    expect(Network.tooWide("10.0.0.0/8")).toBe(true);
    expect(Network.tooWide("10.0.0.0/16")).toBe(false);
    expect(Network.tooWide("2001:db8::/32")).toBe(true);
    expect(Network.tooWide("2001:db8::/48")).toBe(false);
    expect(Network.tooWide("1.2.3.4")).toBe(false);
  });

  it.each([
    ["203.0.113.7", "203.0.113.7"],
    [" 203.0.113.7/32 ", "203.0.113.7"],
    ["2001:db8::1", "2001:db8::1"],
    ["2001:db8::1/128", "2001:db8::1"],
    ["203.0.113.0/24", null],
    ["203.0.113.7/31", null],
    ["2001:db8::/64", null],
    ["2001:db8::1/32", null],
    ["", null],
    [null, null],
    [undefined, null],
    ["203.0.113.7/33", null],
    ["not an ip", null],
    ["203.0.113.7/32/32", null],
  ])("finds the single address in %j", (value, address) => {
    expect(Network.singleAddress(value)).toBe(address);
  });
});
