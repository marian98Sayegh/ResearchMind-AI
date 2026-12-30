import { render } from "@testing-library/react";
import { Value } from "../components/ui";
import { cleanText, microUsd, safeUrl, show, UNKNOWN } from "../lib/sanitize";

describe("sanitize", () => {
  it("allows only http(s) links", () => {
    expect(safeUrl("https://example.org/a?b=1")).toBe("https://example.org/a?b=1");
    expect(safeUrl("http://example.org")).toBe("http://example.org/");
    for (const bad of ["javascript:alert(1)", "JaVaScRiPt:alert(1)", " javascript:alert(1)", "data:text/html,<script>alert(1)</script>", "vbscript:x", "file:///etc/passwd", "//evil.example", "not a url", "", null, undefined, "java\u0000script:alert(1)"]) {
      expect(safeUrl(bad)).toBeNull();
    }
  });
  it("strips control and bidi-override characters but keeps markup as inert text", () => {
    expect(cleanText("a\u202Eb\u0000c\u200Bd")).toBe("abcd");
    expect(cleanText("<img src=x onerror=alert(1)>")).toBe("<img src=x onerror=alert(1)>");
  });
  it("never invents values", () => {
    expect(show(null)).toBe(UNKNOWN);
    expect(show(undefined)).toBe(UNKNOWN);
    expect(show("")).toBe(UNKNOWN);
    expect(show(0)).toBe("0");
    expect(microUsd(null)).toBe(UNKNOWN);
    expect(microUsd(0)).toBe("$0.0000");
    expect(microUsd(1_500_000)).toBe("$1.5000");
  });
});

describe("Value (nested JSON rendering)", () => {
  it("never prints [object Object] for nested metrics", () => {
    const { container } = render(<Value value={{ a: { b: [1, { c: "x" }] }, empty: {}, none: null }} />);
    expect(container.textContent).not.toContain("[object Object]");
    expect(container.textContent).toContain("c");
    expect(container.textContent).toContain("x");
    expect(container.textContent).toContain("\u2014");
  });
});
