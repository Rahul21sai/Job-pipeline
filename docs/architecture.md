# RoleTrail | System architecture and delivery plan

The [V1 workflow architecture](v1-workflow-architecture.md) explains the hourly
source and verification paths, their failure handling and the downstream
application workflow. The [60-workflow catalog](workflow-catalog.md) maps each
workflow to code, storage and recovery steps.

Start with the [RoleTrail monitoring and application diagrams](roletrail-architecture.md) for the current worker, delivery guarantees, approval checks and proposed always-on deployment.

**Goal** — Give one early-career software or AI engineer prompt notice of relevant openings and an application they can review within minutes. A useful result has a direct posting, an explanation of fit, an honest account of uncertainty and a practical next step. Judge the system by interviews per verified application and time to find a worthwhile opening.

See the [product mind map, review findings and proposed shared service](product-design.md). The implementation today serves a single applicant per installation.

See the [implemented collector, identity, account and résumé architecture](collection-architecture.md) for component boundaries, diagrams, failure behavior and a reproducible pilot.

See the [workflow agent and form autofill architecture](workflow-agent.md) for the connection from a vacancy and approved résumé to an employer form and the application ledger.

## Continuous monitoring and application preparation

Run one long-lived `python -m jobfinder.monitor run` process on the machine holding the application databases. Docker Compose starts it on an always-on Linux host and restarts an exited process. Windows Task Scheduler can run it at sign-in. Closing the UI leaves it running. Web requests, dashboard refreshes, Vercel functions and daily digests are outside the time-sensitive path. See [worker setup](monitor-hosting.md) and [the monitoring guide](continuous-monitor.md).

```mermaid
flowchart TD
  A["Persistent scheduler"] --> B["Direct employer feeds"]
  A --> C["Approved static pages"]
  C --> D["Crawl4AI CSS extraction"]
  D --> E["Validate and match new IDs"]
  B --> E
  E --> F[("SQLite observations and alert queue")]
  F --> G["Telegram delivery"]
  F --> H["Local eligibility check"]
  G --> I["Open employer form"]
  H --> J["Save match or evidence-based draft"]
  J --> K["Review résumé"]
  I --> L["Applicant verifies and submits"]
  K --> L
  G --> M["Delivery receipt"]
  M --> F
```

The scheduler claims each due board before the request and stores deadlines and provider cooldowns on disk. It runs up to four fetches in parallel with one active poll per provider or custom host. It spaces consecutive polls on the same provider. Three priority boards target one minute each, two target three minutes, and opt-in static pages run at 15 minutes or slower. The first complete snapshot of each new board is silent. Later complete snapshots queue fresh matches and retire missing entries. A failed check retains the previous complete snapshot and increases the next delay. Old daily watch reservations may delay a handoff.

The alert and Studio executors run independently. In continuous mode a sender checks the durable queue about every second, reserving one alert before calling Telegram. It spaces attempts by at least two seconds after completion. A definite refusal backs off and a lost acknowledgment needs manual reconciliation. An unconfirmed send is held across a restart. A verified acknowledgment is recorded separately from employer publication and detection. Bursts add queue time. Edits use a separate opt-in change queue for previously sent listings. Eligibility still needs a human check.

Studio keeps at most the newest waiting snapshot per board. It saves qualifying jobs and prepares local drafts only with adequate evidence. A crash before capture can be recovered on a later complete snapshot while a job is still visible and fresh. A listing removed before the next check may be missed. The monitor does not use ICA to poll or send notifications. Personal material stays on the worker. Telegram receives the alert text and employer URL.

`data/priority-watch.db` holds schedules, observations, pending deliveries, retry timers, receipts, capture references and heartbeat. `data/jobfinder.db` holds saved jobs, draft versions and application records. An exclusive SQLite transaction on `data/monitor-lock.db` prevents another worker on the same local disk. Independent machines do not share this lock. Keep one live sender. The dashboard reads local status at `/monitor` every 30 seconds and links to a captured record only after verifying the corresponding URL. A separate Vercel workspace does not read those databases.

Treat a heartbeat older than 90 seconds as stale. A healthy heartbeat alone cannot prove source freshness. Inspect last successful checks, pending messages and uncertain receipts. A restart policy handles exits. Use host-level monitoring for host outages and investigate an unhealthy running container. This implementation does not promise instant publication feeds or continuous availability during outages.

## One role from discovery to interview

Imagine a founder posts a hiring link on X, a job alert arrives by mail, and the same opening appears on a company board.

1. The inbox keeps the public link as a lead. Neither social popularity nor a funding announcement establishes a vacancy.
2. The employer adapter finds a specific opening. It records its source ID and URL, where available, and keeps the employer's date separate from when RoleTrail saw it. Several roles can share a careers page.
3. The screening rules check role family, seniority, contract, residence and explicit experience. A missing country on a remote listing requires a check. A testing title is excluded even if it contains “software engineer”.
4. The advisor shows relevant evidence, unresolved questions and the application history. You can compare two résumé texts using the same set of terms. Matching words show coverage only. For every added term, identify a project, your contribution and an outcome you could explain in an interview.
5. When you choose a job, the résumé workflow can produce a PDF from a private master and a personal model account. Check the visible text and page count, review the file, then apply on the employer’s site. Prepare outreach using one role-specific proof point and a single question.
6. Record the submission with the actual date, channel and résumé. Use follow-ups for overdue replies. Confirm interview times before importing them. A private Notion view can track progress and Excel provides a portable snapshot.

## Runtime

The local product has a persistent worker for priority employers, a FastAPI dashboard and a command line. The general scheduler runs bounded scans for broader coverage. They share a private checkout and local SQLite storage. The priority worker continues without a dashboard session.

```mermaid
flowchart TD
  A["Employer boards and public feeds"] --> B["Discovery and identity checks"]
  C["Saved posts, alert mail and private lists"] --> D["Research inbox"]
  B --> E["SQLite records and history"]
  D --> E
  E --> F["Evidence checks and ranked brief"]
  F --> G["Dashboard and personal alerts"]
  F --> H["Selected role and approved résumé"]
  H --> I["PDF checks and outreach draft"]
  I --> J["Applicant reviews and submits"]
  J --> K["Submission and follow-up log"]
  K --> E
  K --> L["Excel export and optional Notion sync"]
  M["Confirmed interview notice"] --> N["Review time and calendar import"]
```

The [agent team](agent-team.md) supports applicant-approved SMTP applications to explicitly advertised employer application mailboxes. Employer web forms have an assisted browser handoff. No applicant account passwords or signed-in browser sessions are needed to collect employer feeds. A saved link, a drafted message, an exported PDF and a submitted application are different events.

## Operating responsibilities

| Responsibility | Inputs and outputs | Failure behavior |
| --- | --- | --- |
| Discover | Configured boards, optional feeds and selected priority employers. The CLI and dashboard use the same sweep. | Record coverage. Keep prior data on failure. An absent result on a partial page cannot prove a closure. |
| Triage | Email links, candidate-saved social posts, startup lists, funding news and imported role snapshots. | Keep a lead separate until its employer and specific role can be checked. Limit raw message handling and discard contact or tracking data. |
| Assess | Compare title, seniority, country, required years, candidate facts, dates, employer evidence and base pay. | Distinguish pass, check and skip. Neither a guessed experience band nor an unsupported salary claim should qualify a role. |
| Prepare | Compare résumé terms, detect gaps, tailor one approved master and show PDF checks. | Unsupported facts and structural changes can block generation. Warnings such as page overflow require human correction. |
| Contact | Draft a short email, referral request, connection note or follow-up from the applicant's own proof. | Applicant-reviewed SMTP outreach records provider acceptance. A native mail or LinkedIn handoff is recorded as sent after the applicant confirms it. |
| Track | Store exact applications, status, history, due dates and responses. Project selected fields into external views. | Keep local history if a provider is unavailable. Resolve ambiguous delivery before retrying. |
| Coordinate | The daily brief identifies priorities, checks, due follow-ups and scanning gaps. | An interrupted scan is visible. No configured delivery means a preview can still be read. |

These are bounded jobs. Most run as ordinary functions and cost no model tokens. The optional model proposes language for a selected résumé or suggests a classification for ambiguous experience. Python owns numeric decisions. This design keeps a bad page, missing model key or unusable AI response from disabling the tracker.

## Data ownership and identity

| Record | Identity and authority | Important fields |
| --- | --- | --- |
| Research employer | Normalized company name within the local watchlist | Aliases, source references, categories and research URL |
| Research signal | Clean public URL | Kind, first observation, review state and optional publication date |
| Imported opening | Source page plus role key, including posting ID where supplied | Employer, title, location, original observation and latest report |
| Discovered job | Source/requisition identifiers and normalized job links, with conservative fallbacks | Description, dates, geography, pay, fit and decision reasons |
| Application | Local application ID | Stage, submission time, response, channel, résumé snapshot and history |
| External mirror | Local ledger identity and application ID | Remote page ID, last known stage and pending operation |
| Notification | Channel-specific delivery reservation or watermark | Scope, date, acceptance and uncertain receipt |

Do not merge founders, brands or companies by fuzzy name alone. Reused company URLs require checking both the title and requisition ID. A link in the research queue and a matching discovered job can coexist. Count applications from the tracker only. Notion sync is one-way and supports a review queue. An edited Excel file is independent of the local database. No background process reads edits back into the ledger.

## Recruiter rubric

| Question | Strong evidence | Action when unknown |
| --- | --- | --- |
| Is the work in scope? | SDE I or II at the right level, backend, full stack, platform, applied AI, ML or agent engineering | Inspect responsibilities. Exclude QA, testing and SDET titles. |
| Can the applicant work there? | Named Indian location or explicit permission to work remotely from India | Ask about payroll country, timezone, relocation and sponsorship. Keep US-only remote separate. |
| Does the threshold fit? | Stated minimum, degree alternative, permitted cohort and documented professional dates | Recheck the complete listing. Keep internships and qualifying employment distinct. |
| Can the applicant defend the résumé? | A shipped change, repository, evaluation, design decision or production result tied to the requirement | Leave gaps visible. Never invent scale, employers, dates or tools. |
| Does the offer warrant time? | Published role-specific base salary, clear contract terms, relevant product and credible development scope | Mark unknown. Compare like currencies and periods. A funding round provides no compensation evidence. |
| Is it still open? | A functioning employer listing with a valid application route and no expired deadline | Reopen immediately before applying. A first sighting does not establish a new posting. |

Company stability, product interest and growth prospects require research and judgment. The advisor does not fabricate precise scores for them. After interviews, record questions and where the evidence fell short. Change recommendations only after reviewing enough applications from comparable roles and channels.

## Security and recovery

- Use a personal machine. Keep the dashboard on loopback. Separate credentials for inbox reading, calendar writes, personal notifications and tracker synchronization limit what any one connector can do.
- Treat job text, posts, message bodies and submitted CSV values as untrusted data. Keep identity, dates and submission answers outside model control. Check extracted links before visiting.
- Back up the database, private configuration and master résumés separately from Git. Stop local writers before a file copy, or use SQLite's online backup facility. Restore to a separate path and verify row counts before replacing a working copy.
- Compare the latest successful check with the latest attempted check. Inspect partial coverage before assuming a quiet market. On an uncertain delivery, inspect the external record or inbox first. Keep the provider receipt until the outcome is known.
- Do not expose this service publicly. Any future hosted version needs authenticated access, isolation of personal data, secret rotation and a separately controlled PDF worker.

## Rollout and validation

| Phase | What to enable | What proves it is useful |
| --- | --- | --- |
| First session | Import private files, check a real listing and preview the dashboard | Repeat import adds no duplicates. Distinct job IDs on one page survive. No invented submissions. |
| First week | Enable priority boards, observe coverage and review the daily queue | Track sources that returned useful openings, rejected test titles, unknown locations and time from first observation to review. |
| Selected applications | Add a private master and personal provider, inspect a one-page PDF and record genuine submissions | Before/after term coverage uses one denominator. Every new claim has evidence. Submission time is distinct from draft time. |
| Personal connections | Test one channel at a time, starting with preview, then verify one intended delivery or sync | Replays do not duplicate a row or blindly repeat an uncertain delivery. The external view contains no résumé or message body. |
| Subsequent work | Expand only productive boards and improve closure detection for complete source snapshots | Compare interview and response rates by channel. Investigate closed jobs, false exclusions and gaps before adding volume. |

The local schedule requires an awake host. A separate assistant schedule can research public listings and add review rows to Notion without access to a computer's private SQLite store. A shared Notion view connects these workflows, but a cloud search cannot run local commands on an offline laptop.

## Implementation map

Start with [discovery](discovery.md), [research and scheduling](workbench.md), [market rules](market.md), [inbox and interviews](inbox.md), [connections](connections.md), [application tracking](application-tracker.md) and [the source review](research-decisions.md). Local configuration belongs in the ignored profile and environment files. Never put real candidate details in the examples.
