import { goBack, navigate } from "../lib/workspace";

export interface Crumb { label: string; href?: string }

/** Back button + breadcrumb trail for a nested screen. Breadcrumb links are real anchors (open in a new tab works) that navigate in-app. */
export function Crumbs({ trail, fallback = "#/projects" }: { trail: Crumb[]; fallback?: string }) {
  return (
    <div className="crumbbar">
      <button type="button" className="ghost sm back" onClick={() => goBack(fallback)} aria-label="Back">← Back</button>
      <nav aria-label="Breadcrumb">
        <ol className="crumbs">
          {trail.map((c, i) => {
            const last = i === trail.length - 1;
            return (
              <li key={i} aria-current={last ? "page" : undefined}>
                {c.href && !last ? <a href={c.href} onClick={(e) => { if (e.button === 0 && !e.metaKey && !e.ctrlKey && !e.shiftKey) { e.preventDefault(); navigate(c.href!); } }}>{c.label}</a> : <span>{c.label}</span>}
              </li>
            );
          })}
        </ol>
      </nav>
    </div>
  );
}
