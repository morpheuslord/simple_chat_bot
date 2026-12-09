/** Display helpers. Every one of them accepts junk and answers with a dash. */
export class Format {
  static readonly dash = "—";

  private static num(value: string | number | null | undefined): number | null {
    if (value === null || value === undefined || value === "") return null;
    const n = typeof value === "number" ? value : Number(value);
    return Number.isFinite(n) ? n : null;
  }

  /** Money: 2 decimals from one dollar up, otherwise enough digits to show the first significant ones. */
  static usd(value: string | number | null | undefined): string {
    const n = Format.num(value);
    if (n === null) return Format.dash;
    const abs = Math.abs(n);
    if (abs === 0) return "$0.00";
    if (abs >= 1) return `${n < 0 ? "-" : ""}$${abs.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    const digits = Math.min(8, Math.max(4, 2 - Math.floor(Math.log10(abs)) + 1));
    return `${n < 0 ? "-" : ""}$${abs.toFixed(digits)}`;
  }

  static int(value: number | string | null | undefined): string {
    const n = Format.num(value);
    return n === null ? Format.dash : Math.round(n).toLocaleString("en-US");
  }

  /** Fraction (0-1) as a percent. */
  static pct(fraction: number | null | undefined, digits = 1): string {
    const n = Format.num(fraction);
    return n === null ? Format.dash : `${(n * 100).toFixed(digits)}%`;
  }

  static ms(value: number | null | undefined): string {
    const n = Format.num(value);
    if (n === null) return Format.dash;
    return n >= 1000 ? `${(n / 1000).toFixed(2)} s` : `${Math.round(n)} ms`;
  }

  static dateTime(iso: string | null | undefined): string {
    if (!iso) return Format.dash;
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? Format.dash : d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "medium" });
  }

  static shortId(id: string | null | undefined): string {
    return id ? id.slice(0, 8) : Format.dash;
  }

  static truncate(text: string | null | undefined, max = 80): string {
    if (!text) return "";
    return text.length > max ? `${text.slice(0, max)}…` : text;
  }

  /** Splits a textarea into trimmed, non-empty lines. */
  static lines(text: string): string[] {
    return text
      .split(/\r?\n/)
      .map((l) => l.trim())
      .filter(Boolean);
  }
}
