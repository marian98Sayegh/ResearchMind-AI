import fs from "node:fs";
import path from "node:path";

/** Guards the bug where a variable defined only in the light :root leaked into dark (a light sidebar inside a dark app):
 *  every themed colour variable must be declared for BOTH themes. */
const css = ["styles.css", "design.css"].map((f) => fs.readFileSync(path.join(__dirname, "..", f), "utf8")).join("\n");
const declared = (selector: RegExp) => {
  const names = new Set<string>();
  for (const m of css.matchAll(selector)) for (const v of m[1].matchAll(/(--[\w-]+)\s*:/g)) names.add(v[1]);
  return names;
};
const light = declared(/(?:^|\n):root\s*\{([^}]*)\}/g);
const dark = declared(/:root\[data-theme="dark"\]\s*\{([^}]*)\}/g);
const THEMED = ["--bg", "--bg2", "--surface", "--surface-solid", "--surface2", "--ink", "--muted", "--line", "--line2", "--brand", "--brand-hover", "--brand-ink", "--brand-soft", "--accent", "--grad", "--btn-ink",
  "--nav-solid", "--nav-solid2", "--nav-bg", "--nav-ink", "--nav-muted", "--nav-line", "--nav-hover", "--nav-on", "--ok", "--ok-bg", "--warn", "--warn-bg", "--err", "--err-bg", "--info-bg", "--shadow", "--shadow-hi", "--aurora"];

describe("theme tokens", () => {
  it.each(THEMED)("%s is defined for light and for dark", (v) => {
    expect(light.has(v), `${v} missing in light`).toBe(true);
    expect(dark.has(v), `${v} missing in dark`).toBe(true);
  });
  it("does not hard-code a light or dark page colour on the shared shell", () => {
    const shell = css.match(/\.sidebar\{[^}]*\}/g)?.join(" ") ?? "";
    expect(shell).not.toMatch(/background:\s*#(?:fff|f[0-9a-f]{5})/i);
  });
});
