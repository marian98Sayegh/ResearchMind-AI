import type { ReactNode } from "react";

const base = { width: 18, height: 18, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", strokeWidth: 1.8, strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": true } as const;
const I = (d: ReactNode) => (p: { size?: number }) => <svg {...base} width={p.size ?? 18} height={p.size ?? 18}>{d}</svg>;

/** ResearchMind mark: a hexagonal lens (the lab's viewport) with an "R" stem and three orbiting evidence nodes. */
export const Logo = ({ size = 26 }: { size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true">
    <path d="M16 2l11.5 6.5v13L16 28 4.5 21.5v-13z" fill="#5b4cf0" /><path d="M16 28l-11.5-6.5L16 15l11.5 6.5z" fill="#22d3ee" opacity=".55" />
    <path d="M12 21V11h5a3 3 0 010 6h-5m5 0l3.5 4" stroke="#fff" strokeWidth="2.2" fill="none" strokeLinecap="round" strokeLinejoin="round" />
    <circle cx="24" cy="9" r="1.6" fill="#fff" /><circle cx="8" cy="23" r="1.3" fill="#fff" opacity=".8" />
  </svg>
);
export const IconMenu = I(<><path d="M4 7h16M4 12h16M4 17h16" /></>);
export const IconPlus = I(<><path d="M12 5v14M5 12h14" /></>);
export const IconFolder = I(<><path d="M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2z" /></>);
export const IconDoc = I(<><path d="M7 3h7l5 5v13H7z" /><path d="M14 3v5h5M10 13h6M10 17h6" /></>);
export const IconAlert = I(<><path d="M12 3l10 18H2z" /><path d="M12 10v5M12 18h.01" /></>);
