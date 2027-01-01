import "@testing-library/jest-dom/vitest";

// Tests exercise the app after the public landing page; the landing page has its own tests.
beforeEach(() => { try { window.sessionStorage.setItem("rm-entered", "1"); } catch { /* ignore */ } });
window.scrollTo = (() => {}) as typeof window.scrollTo; // jsdom does not implement it
afterEach(() => { window.history.replaceState(null, "", "/"); }); // workspace routes live in the URL: do not leak one test's screen into the next
