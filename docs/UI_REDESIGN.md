# Dashboard redesign (design system v3, "deep navy glass")

Scope: presentation only. Routes, state management, API client, contracts and backend are unchanged.

## 1. Audit (what existed)
- React 18 + TypeScript + Vite, hash routes, no UI library, system font stack (the CSP allows no external fonts). One stylesheet driven by CSS variables, light and dark themes.
- Public site: Home (animated lab scene), How it works, Meet the agents, About. Auth: sign in / create account / verify / reset, plus "Developer access" (API token). Workspace: My projects, project view with tabs Overview, Live lab, Plan, Runs & activity, Report, Contradictions, Metrics, Models; new-project wizard; account panel.
- Data comes only from the server. Where the server has nothing the UI shows "—" or an empty state; the redesign keeps that rule.

## 2. Design system
| Token / piece | Definition |
|---|---|
| Surfaces | translucent "glass" cards (`--surface`, 1px `--line` border, blur) over a fixed aurora gradient (`--aurora`); dialogs and the sidebar are opaque on purpose |
| Colour | navy/violet base; one gradient `--grad` (violet → blue → cyan) for primary actions, progress and key numbers; `--accent` cyan for focus and active tab; status colours ok / warn / err / info |
| Type | serif display (`--display`) for page and project titles, system sans for UI, tabular numerals for metrics, small-caps style labels |
| Components | buttons (primary gradient, ghost), inputs with focus ring and invalid state, cards, KPI, tabs, pills, callouts, tables, details, empty/loading/error states |
| New components | `Ring` (circular progress), `VerdictBar` (PASS / FAIL / INSUFFICIENT_EVIDENCE / NEEDS_REVIEW proportions with legend), evidence chain (Source → Claim → Evidence → Verdict) in the citation card |
| Themes | Dark is the default; Auto follows the OS; Light is fully styled |
| Responsive | breakpoints 1100 / 860 / 560 / 380 px; sidebar becomes a drawer; tabs scroll with an edge fade; KPI and verdict grids collapse to 2 then 1 column; no horizontal page scroll |

## 3. What changed per screen
Landing, sign in / register, My projects (verdict bar per project from real claim counts), project header (progress ring from the approved target), Overview (new "Verification results" card), Live lab, Plan, Runs & activity, Report (verdict cards, citation chips, evidence chain), Contradictions, Metrics, Models, new-project wizard, account panel, mobile drawer.

## 4. Files
New: `frontend/src/design.css`, this document. Modified: `frontend/src/main.tsx` (loads it), `components/ui.tsx` (+ `Ring`, `VerdictBar`, INSUFFICIENT_EVIDENCE glyph), `pages/ProjectView.tsx`, `pages/OverviewTab.tsx`, `pages/MyProjects.tsx`, `pages/ReportTab.tsx`, `lib/theme.ts` (default theme is dark), `vite.config.ts` (unit-test timeout 20 s: one heavy test exceeded 5 s when the machine was loaded).

## 5. Verification (this machine, 2027-01-01)
`tsc` clean; Vitest 112 passed / 7 skipped (three consecutive runs); `vite build` OK; Playwright e2e 2 passed; backend `pytest` 495 passed (disposable databases). No horizontal overflow at 390, 820 and 1440 px on any screen captured.

## 6. Known limitations
- Status values are shown as the server sends them (e.g. `AWAITING_APPROVAL`); friendlier labels would need test and contract updates.
- The project header repeats on every tab and is tall on small screens.
- The dashboard has no "recent reports" list across projects: the API offers one report per project, so it would need extra requests per project; not added to avoid invented or costly data.
- Dialogs opened from the sidebar live inside it (pre-existing); they are fixed-position and work, but would be cleaner in a portal.
- Fonts are the system stack (no webfont) by CSP design. Screenshots of the demo were captured from a local fixture database; review them before publishing.

## 7. Theme and navigation fixes (second pass)
- **Light sidebar in dark mode, cause:** `--nav-solid` was declared only in the light `:root`; the dark rule did not redeclare it, and both `:root` rules match in dark, so the sidebar kept the light value. Fixed by declaring it in both themes. `src/test/theme-css.test.ts` now fails if any themed variable is missing for either theme.
- **Dialogs:** rendered through a portal on `<body>` (`components/modal.tsx`), so they cannot be clipped or covered by the sidebar's stacking context; they inherit the theme from `<html data-theme>`. Escape closes them.
- **Public pages** now follow the chosen theme (they were always dark); `index.html` starts in dark so there is no light flash.
- **Routes:** `#/projects` (My projects) and `#/projects/<id>[/<tab>]`. Deep links, reload, browser Back/Forward work. Tab changes replace the history entry (tabs are one page); opening a project pushes one.
- **Back and breadcrumbs** on project pages (`components/nav.tsx`): Back uses history when the user came from inside the app and falls back to My projects when the page was opened directly. Unknown project ids show a message with a link.
- **Mobile drawer:** opens from the top bar, closes with the ✕ button, Escape, the scrim, or by choosing an item.
- Tests: `navigation.test.tsx` (6), `theme-css.test.ts` (35), Playwright `e2e/navigation.spec.ts`.
