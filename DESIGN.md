# RoleTrail · Graphite & Cobalt

RoleTrail helps a developer spend time preparing for interviews. A new opening should lead to three quick decisions. Can I apply from here? What evidence supports this match? What will happen if I continue?

## Direction and baseline

The existing Python and FastAPI workspace renders HTML, CSS and JavaScript from local files. Preserve its URLs, owner checks, server-side decisions, private SQLite data, hosted storage adapter and application receipts. The browser can report an action only after the corresponding service confirms it.

The starting build at `30877fb` used several green palettes, inconsistent navigation on phones, independent theme scripts and one large tile per specialist. Discovery, résumé review and tracker records already had useful data. The shared shell, denser rows and contextual actions build on those routes. The supplied brief and the archived review of the Stitch screens informed this pass. The December opportunity review follows the shared Graphite & Cobalt conversation. The separate original Stitch screens were unavailable for pixel comparison.

| Influence | What to carry into RoleTrail |
| --- | --- |
| [Attio](https://attio.com/help/reference/managing-your-data/views/create-and-manage-table-views) · 65% | Calm information hierarchy, saved views, compact records and editable columns |
| [Linear](https://linear.app/docs/search) · 20% | Direct keyboard access, predictable selection and focus after navigation |
| [Vercel](https://vercel.com/docs/observability/runtime-logs) · 10% | Readable event time, failure detail and evidence of execution |
| [Simplify](https://simplify.jobs/) · 5% | Short path between an opening, the selected résumé and the application record |

The weights express design priorities. Use RoleTrail’s geometric R mark, original wording and live workspace state. Show company initials derived from the recorded name, never a guessed logo.

## Semantic palette

Use the custom properties in `jobfinder/ui/workspace.css`. Components consume roles. Theme-specific values live in the shared palette. The legacy aliases bridge older templates until they can use the shared names directly.

| Token after `--rt-` | Light | Dark | Use |
| --- | --- | --- | --- |
| canvas | #FFFFFF | #17181B | Page |
| surface | #FFFFFF | #1D1E22 | Panels, menus, tables |
| rail | #F7F8FA | #1D1E22 | Navigation, quiet headings |
| soft | #F0F2F5 | #24262C | Grouped controls, hover |
| ink | #20232A | #F0F1F3 | Primary content |
| secondary | #5F6673 | #AFB4BF | Supporting text |
| border | #E5E7EB | #303238 | Decorative separators |
| control | #9299A5 | #727886 | Defined control edges |
| action / action-text | #23262F / #FFFFFF | #EFF0F4 / #17181B | Default primary operation |
| action-hover | #3A3E49 | #D8DCE6 | Primary hover |
| accent / active | #345BCC / #E8EEFF | #8BA4FF / #26314F | Link, selection and current location |
| ring | #496FD9 | #9DB4FF | Keyboard focus |
| ok / positive | #12664C / #E6F6EF | #89D8B7 / #1C3831 | Verified or complete |
| warning-text / warning | #855009 / #FFF4E0 | #F2C684 / #3C2C18 | Needs attention or confirmation |
| error-text / error | #A12B2A / #FFF1F0 | #FFADA2 / #411F20 | Failed, blocked or stopped |

The theme initializer runs before the page body. Light, Dark and System are stored as `roletrail-theme` in this browser. The default is System. The OS preference can change while the tab is open. Explicit choices stay fixed, and changes propagate to other tabs on this origin. If storage is denied the current page remains usable.

## Type, rhythm and composition

- Use Inter for content and UI. Keep short labels at 12–13 px, rows at 13–14 px, section headings at 16–18 px and primary headings at 24–26 px on desktop. Use 22 px on narrow screens. Use weights near 450 for body copy, 550 for controls and 620–650 for headings. Apply tight tracking only to headings.
- Use Geist Mono mainly at 11–13 px for numbers, timestamps, commands, hashes and shortcuts. Use tabular numerals where values update. Both variable fonts are local Latin subsets with OFL licenses in `jobfinder/ui/fonts`. System fonts provide other scripts.
- Use a 4 px base with 8, 12, 16, 20, 24 and 32 px steps. Use 6 px control corners, 8 px panels, one-pixel separators and 12 px corners for the search overlay. Reserve shadows for elevated controls. Avoid decorative gradients, glass, pulsing activity and large statistic cards.
- Desktop navigation is 236 px. At 850 px or less use a compact top bar and expandable navigation. Collapse secondary panels below the primary task. Keep the page within the viewport. A dense table or board can have a dedicated horizontal scroll area.
- Aim for 40–48 px single-line rows. Let evidence, descriptions and long employer names increase row height. Keep ordinary actions at least 32 px high, navigation around 40–44 px on touch screens and targets at least 24 px or sufficiently separated. Use outline icons at 16–18 px with rounded 1.6–1.8 px strokes.

## Components and behavior

| Surface | Contract |
| --- | --- |
| Workspace | One current destination, persistent search, grouped navigation and a status link. Additional tools stay reachable under More tools. Only local workspaces show the priority monitor. |
| Command palette | Ctrl+K or ⌘K opens search. Slash works outside text entry. Arrow keys choose, Enter follows the selected link, Escape closes and returns focus. Look up pages, appearance, jobs, companies, contacts and applications. Search never authorizes a submission. |
| Home | Show real matches, current blockers and actionable next steps. New accounts see setup and import options. Keep employer source health distinct from the number of captured jobs. |
| Opportunities | Table and grid share the same query. Sortable headers indicate direction. Let the user change column visibility and order, save named views, filter by scope and reopen a job through its URL. Presets cover AI, SDE, backend, startups, enterprise and international remote. Employer categories depend on available evidence. |
| Detail | Keep filters and selection when opening a job. Lead with title, company, location, source and eligibility evidence. Return focus on close. Show unknown requirements as unknown. A remote listing still needs a work-location check. |
| Résumé studio | Compare visible evidence with the job description, select whole bullets and inspect the text recovered from the PDF. Show versions, approval and the exact keywords. A revised document needs a new approval. |
| Approvals | Separate items requiring review from authorized deliveries and past attempts. Before authorizing, show the destination, sender, content, selected attachment and expiry. An uncertain send requires investigation. |
| Applications | Table and Kanban reflect the same stored records. Offer a keyboard path for stage changes. Require submission evidence before logging a sent application. Keep answer history optional, encrypted, collapsed by default and out of bulk exports. |
| Inbox and relationships | Group recruiter activity, interviews, delivery issues, source events and follow-ups. Preview selected social links before storing them. Keep contact history private. Make follow-up dates and source links actionable. |
| Agents | A compact specialist list shows the action, state, dependency and current detail. Filter by status. Signed-off work has a receipt and a time. No decorative live counters. |
| Monitor | Distinguish configured cadence, worker heartbeat, latest successful check, publication, first detection and actual change. A failure cannot establish that an opening closed. Surface stale data and incomplete coverage. |
| Forms | Use an explicit label, instruction and field-level feedback where possible. Preserve user input when a request fails. Keep authorization, removal and external delivery separate from navigation. |

## Interaction and accessibility

Use native controls and dialogs. Show a 2 px focus ring with a 2 px offset. Every icon-only operation needs an accessible name. Status text accompanies color. Target at least 4.5 to 1 for ordinary text and 3 to 1 for large text and control boundaries. Keep keyboard behavior independent of dragging. Respect reduced motion, preserve logical tab order and return focus after closing a panel. Avoid background refresh while the user edits, reads a dialog or has hidden the page.

A loading label or busy state precedes a request. Bind results to the latest query. Debounce search by 180 ms and cancel obsolete requests. Escape untrusted text and use explicit internal destinations. A failed request offers a retry or clear recovery step. Distinguish empty results from unconfigured inputs and failed requests. Never turn missing data into a score, a successful scan or a job submission.

### Job review and 2D motion

Keep job details in one reading column. A 628 px drawer expands to the viewport width on phones. Its top bar keeps the current position, previous and next controls, and close action visible. The selected job stays in the URL, and moving through the page replaces that selection in browser history. Opening a different job discards the previous draft and cancels its pending review. A failed review leaves the original posting, filters and bookmark available.

| Focus | Keys | Result |
| --- | --- | --- |
| Result title | Up or Down, then Enter | Move to an adjacent title and open its job |
| Open job, outside text entry | Alt + Up or Down | Inspect an adjacent job on this page |
| Review tab | Left, Right, Home or End | Activate and focus a tab while preserving draft edits for this job |
| Job panel | Escape | Return to the feed and focus the selected job when it remains in the results |

The three tabs share a cobalt underline. Translate it horizontally in 175 ms. A new section enters from the direction of travel over 150 ms. The panel enters by 52 px over 200 ms, with a separate backdrop fade. Keep the rail stationary during supported same-origin page transitions. The command palette, filters and layout switch use small translations. Browsers without page transitions navigate normally. With reduced motion enabled, render the final positions immediately.

**Evidence** uses a text count and a small strip in required-item order. Preferred items stay outside this count. The panel lists the captured wording, the decision, a relevant approved line when available and the reason for review. An unsupported claim only describes a gap in this résumé. No matching text can prove work authorization, change eligibility or authorize a send.

**Comparison** keeps employer names in column headings and labels in the first column. Narrow screens scroll the matrix independently. Funding news, contacts and market categories describe employer context. Each role still needs job-specific evidence.

## Implementation and review

The reusable code is in `workspace_ui.py`, `ui/workspace.html`, `ui/workspace.css`, `ui/theme.js` and `ui/workspace.js` under `jobfinder`. Keep private records out of HTML templates. The import preview allows the two shared scripts by content hash. Make changes to the shared scripts at their source so the policy stays synchronized.

For every release, review both themes at 1440, 820 and 390 px. Check 320 px on small forms. Verify the system theme switch, storage denial, keyboard-only operation, saved views, HTML-like titles, empty data, network failures and long text. Inspect timestamps and status changes against stored records. Run the browser tests on an isolated database with outbound delivery mocked. Use [the operating guide](docs/graphite-workflows.md) for service boundaries and [the original product review](docs/product-design.md) for evidence rules.

## Monitoring and approval evidence

Use the [monitoring architecture](docs/roletrail-architecture.md) to interpret the status fields. The first line describes the process. The board summary uses the last successful observation of each enabled source and marks it late after two intervals. Keep the latest failure visible even when the last success was recent. A missing observation and a future clock each get their own text. Use the neutral surface for the summary and warning text for exceptions. No data means no ratio.

Show the employer time, first detection and recorded confirmation independently. Omit intervals when start or end is missing or reversed. A confirmed change that invalidates an email packet needs a new listing review. Keep the review step separate from the delivery receipt. The final submission record carries the approved file or an explicit missing-file state.
