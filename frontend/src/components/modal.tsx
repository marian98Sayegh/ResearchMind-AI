import { useEffect, type ReactNode } from "react";
import { createPortal } from "react-dom";

/** Dialog rendered in a portal on <body>: it can never be clipped or covered by the sidebar's or the page's stacking contexts,
 *  and it still inherits the theme because the theme lives on <html data-theme>. Escape closes it. */
export function Modal({ label, onClose, children }: { label: string; onClose?: () => void; children: ReactNode }) {
  useEffect(() => {
    if (!onClose) return;
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", esc);
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => { window.removeEventListener("keydown", esc); document.body.style.overflow = prev; };
  }, [onClose]);
  return createPortal(<div className="modal" role="dialog" aria-modal="true" aria-label={label}>{children}</div>, document.body);
}
