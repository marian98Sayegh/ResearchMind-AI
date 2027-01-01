import { useCallback, useEffect, useState } from "react";

export type ThemeChoice = "system" | "light" | "dark";
const KEY = "rm-theme"; // a display preference only; never a token or any research data

// The product identity is dark navy, so that is the default; "Auto" follows the OS when chosen.
function read(): ThemeChoice {
  try { const v = window.localStorage.getItem(KEY); return v === "light" || v === "dark" || v === "system" ? v : "dark"; } catch { return "dark"; }
}
const systemDark = () => typeof window.matchMedia === "function" && window.matchMedia("(prefers-color-scheme: dark)").matches;

/** Applies the chosen theme to <html data-theme>. "system" follows the OS and updates live. */
export function useTheme() {
  const [choice, setChoice] = useState<ThemeChoice>(read);
  const apply = useCallback((c: ThemeChoice) => { document.documentElement.dataset.theme = c === "system" ? (systemDark() ? "dark" : "light") : c; }, []);
  useEffect(() => {
    apply(choice);
    if (choice !== "system" || typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const on = () => apply("system");
    mq.addEventListener?.("change", on);
    return () => mq.removeEventListener?.("change", on);
  }, [choice, apply]);
  const set = (c: ThemeChoice) => { setChoice(c); try { window.localStorage.setItem(KEY, c); } catch { /* private mode: keep it for this tab */ } };
  return { choice, set };
}
