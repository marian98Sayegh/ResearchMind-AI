/**
 * Rendering policy: everything that comes from the API (titles, abstracts, quotes, rationales, markdown) is UNTRUSTED text.
 * React escapes text nodes, and this app never uses dangerouslySetInnerHTML or innerHTML. These helpers add two more defences:
 *  - cleanText strips control and bidi-override characters that can disguise text;
 *  - safeUrl only lets http(s) links through (no javascript:, data:, vbscript: ...), and links are rendered with rel="noopener noreferrer".
 */
// eslint-disable-next-line no-control-regex
const CONTROL = /[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F-\u009F\u200B-\u200F\u202A-\u202E\u2066-\u2069\uFEFF]/g;

export function cleanText(value: unknown): string {
  if (value === null || value === undefined) return "";
  return String(value).replace(CONTROL, "");
}

export function safeUrl(value: unknown): string | null {
  const raw = cleanText(value).trim();
  if (!raw) return null;
  try {
    const u = new URL(raw);
    return u.protocol === "http:" || u.protocol === "https:" ? u.toString() : null;
  } catch {
    return null;
  }
}

/** Shown wherever a value is unknown. The dashboard never substitutes a made-up number. */
export const UNKNOWN = "—";

export function show(value: unknown): string {
  const s = cleanText(value);
  return s === "" ? UNKNOWN : s;
}

export function microUsd(value: number | null | undefined): string {
  return value === null || value === undefined ? UNKNOWN : `$${(value / 1_000_000).toFixed(4)}`;
}
