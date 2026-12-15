/** Light client-side check for IP and CIDR text. The server is the real authority. */
export class Network {
  static isIpv4(text: string): boolean {
    const parts = text.split(".");
    return parts.length === 4 && parts.every((p) => /^\d{1,3}$/.test(p) && Number(p) <= 255);
  }

  static isIpv6(text: string): boolean {
    if (!/^[0-9a-fA-F:]+$/.test(text) || !text.includes(":") || text.includes(":::")) return false;
    const doubles = text.split("::").length - 1;
    if (doubles > 1) return false;
    const groups = text.split(":").filter((g) => g !== "");
    if (groups.some((g) => g.length > 4)) return false;
    return doubles === 1 ? groups.length <= 7 : groups.length === 8 && !text.startsWith(":") && !text.endsWith(":");
  }

  static isNetwork(value: string): boolean {
    const text = value.trim();
    const [addr, prefix, extra] = text.split("/");
    if (extra !== undefined || !addr) return false;
    const v4 = Network.isIpv4(addr);
    const v6 = !v4 && Network.isIpv6(addr);
    if (!v4 && !v6) return false;
    if (prefix === undefined) return true;
    if (!/^\d{1,3}$/.test(prefix)) return false;
    return Number(prefix) <= (v4 ? 32 : 128);
  }

  /**
   * The one address a network names: "203.0.113.7", "203.0.113.7/32" and "2001:db8::1/128" all name
   * a single address. A wider range or anything that is not a network gives null.
   */
  static singleAddress(value: string | null | undefined): string | null {
    const text = (value ?? "").trim();
    if (!Network.isNetwork(text)) return null;
    const [addr, prefix] = text.split("/") as [string, string | undefined];
    if (prefix === undefined) return addr;
    return Number(prefix) === (Network.isIpv4(addr) ? 32 : 128) ? addr : null;
  }

  /** The API refuses very wide networks: wider than /16 (IPv4) or /48 (IPv6). */
  static tooWide(value: string): boolean {
    const [addr, prefix] = value.trim().split("/");
    if (prefix === undefined || !addr) return false;
    return Number(prefix) < (Network.isIpv4(addr) ? 16 : 48);
  }
}
