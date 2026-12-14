# RoleTrail engineering specification

**Handoff for Balaji · 13 December 2026 · Baseline [3f4293c](https://github.com/Rahul21sai/Job-pipeline/commit/3f4293c93c7f62fb45d44a6c95c1f7caece2d404)**

**Build on the existing Python application.** A single applicant should be able to discover a suitable engineering opening, see the employer’s link within minutes, review a truthful résumé, apply once and learn which sources lead to interviews. Keep one persistent local installation per applicant. Start in preview, with every external send disabled.

This document governs implementation and release decisions on this branch. The [resource index](resources/README.md) explains the accompanying data. Begin with [T0 in the roadmap](#92-implementation-roadmap-in-execution-order). For a quick offline check, import [company leads](resources/companies.csv) and [historical postings](resources/historical-openings.csv) into a disposable database as described in the index. The [60-workflow register](resources/workflows.csv) maps each workflow to its trigger, result, recovery and code. A listed feature or historical record does not establish that any account, feed or deployment is live.

**Reading order** · [Requirements](#1-project-understanding) · [Architecture](#2-system-architecture) · [Pipeline](#3-end-to-end-pipeline) · [Storage](#4-data-model-and-state-transitions) · [Reliability](#5-production-readiness) · [Build and run](#6-implementation-plan) · [Tests](#7-testing-strategy) · [Simplification](#8-architecture-review) · [Release](#9-final-recommendation-and-release-gates)

> **Release status** — The baseline supports a local pilot. Personal alert routing was corrected in `1a641e0`. Live provider delivery and a real application still need the gates in §9. [plan.md](plan.md) records current progress and evidence. A new clone has no live applicant data. Start with the [setup and offline replay](#63-local-setup-and-configuration).

## 1. Project understanding

### 1.1 Problem, scope and measurable outcome

Job seekers repeatedly check the same employers across career sites, social posts, agency leads and email. Duplicate listings hide real openings. A generic remote label can conceal a residence restriction. A fast draft is useless if it invents experience or the applicant cannot reconstruct what was sent.

**First useful result.** A new backend job posted by one employer also arrives by Telegram and LinkedIn. After verification there is one actionable opening, three traceable observations and at most one accepted new-job alert for the recognized identity. A failed PDF leaves the alert intact. Review and submit once, then reopen the exact file, channel and follow-up date from the application. When the three sources disagree, preserve the differences for review.

| Label | Meaning in this plan |
| --- | --- |
| Confirmed | Product direction from the project discussion. Preserve it through implementation. |
| Existing | Capability in the baseline source. May need setup, permission and a live acceptance test. |
| Recommended | Engineering choice for this release, including a proposed test or a gap to close. |
| Open | Requires an owner decision. The conservative default is stated explicitly. |

### 1.2 Confirmed functional requirements

| ID | User outcome | Definition of done |
| --- | --- | --- |
| R1 | Watch the market continuously | Broad discovery covers selected employers, startups, product companies, large enterprises and remote boards. A faster editable watchlist reports last successful checks, changes and failures even when the browser closes. |
| R2 | Keep relevant opportunities visible | **For you** prioritizes SDE I/II, backend, platform, applied, generative and agentic AI. Exclude QA, testing and SDET here. **All jobs** preserves broader captured roles and other disciplines. Include Bengaluru, other Indian cities, worldwide and US/international opportunities with explicit work-location evidence. |
| R3 | Know what is verified | Keep employer listings, funding and company intelligence, job-board leads, recruiter introductions and social signals distinct. Record employer, requisition, source, original link, application URL and observation times. Retain uncertain records for review. |
| R4 | Decide quickly | Show eligibility, reasons, gaps, work mode, comparable pay, freshness, source coverage and the next action. Support search, saved views, categories and bookmarks. A fast alert is a prompt to review. |
| R5 | Prepare truthful applications | Start a draft independently of alert delivery when inputs qualify. Use approved experience only, compare coverage before and after, verify the actual one-page PDF and retain the reviewed version. |
| R6 | Apply with control | Use a reviewed manual handoff by default. Offer a separately approved, single-use action on a supported Lever form or a separately authorized application email. Preserve the official portal, prevent duplicate attempts and give the applicant a stop control. |
| R7 | Use people and early signals | Research recently funded companies, founders, teams, agencies and referrals. Review one relevant outreach draft at a time. Keep LinkedIn actions manual. Record contacts, conversations and next steps privately. |
| R8 | Learn from outcomes | Log the channel, submission, evidence, exact résumé, opted-in answers, replies, assessments, interviews, offers and follow-ups. Show table and board views, export snapshots and optionally mirror to Notion. Compare results by source and version. |
| R9 | Coordinate the work | One manager retains job context across eight specialist tools. Display progress, failure, pending decisions and the next action. Preserve keyboard search and a responsive light/dark workspace. |

**Quality requirements.** Use one deterministic rule set in CLI, HTTP and scheduled work. Preserve uncertainty and human authority. Keep private data under the applicant’s control. An unavailable provider cannot erase prior evidence. Reads, previews and retries must never grant permission to send. Make essential review, history and exports usable offline. Network collection and delivery require connectivity. Tests must run without real accounts, a personal résumé, live boards or model spend.

**Recommended pilot targets.** Over two weeks compare five chosen boards with an independent manual sample and existing alerts. Aim for permitted 1–3 minute polls and a reviewable draft within five minutes of known feed visibility for eligible, complete postings with a master present. Report failures and missing timestamps. Do not promise first application, exhaustive coverage, interviews or an offer.

### 1.3 Decisions and corrections

| Prior idea or ambiguity | Decision and reason |
| --- | --- |
| Start a new product or reuse the code | Continue RoleTrail in `Rahul21sai/Job-pipeline`. Earlier Job-finder / Req Radar material informs requirements. Its build instructions, old counts and credentials are historical. |
| Broad coverage versus a narrow personal feed | Keep the inventory and a personal projection. A city-wide technical monitor can show senior jobs. Its title filter cannot decide personal eligibility. |
| Earlier manual-only submission rule versus later automation | Keep the applicant in control of portal submission. A supported Lever form requires the applicant to approve the completed form and initiate one attempt in the extension. An employer email requires its own authorization. A bookmark, a manager task, a draft or a general opt-in never authorizes a submission. |
| Continuous monitoring versus scheduled hosting | Use an awake persistent host for the fast path. Keep the independent private hosted pilot optional. These installations have separate data and clocks. |
| More agents or more applications as the success metric | Use one manager with ordinary functions. Measure new eligible openings, delivery quality, useful applications and interviews. Reject bulk applications, bulk contact harvesting, hidden résumé keywords and unsupported career claims. |
| Design references | Keep the existing Graphite & Cobalt implementation. Use the supplied Stitch direction, Jobs in BLR search patterns, Attio-style density and Linear-style navigation as review criteria. Keep jobs, evidence and next actions prominent. Avoid a dashboard redesign in the reliability work. |

**Assumptions.** Each collaborator uses a clean clone and supplies their own inputs. Production means a private, single-owner pilot. No shared account or multi-tenant access is assumed. No employer preference, compensation threshold, live deployment, provider account or schedule is inferred from a resource row.

## 2. System architecture

### 2.1 Complete runtime and trust boundaries

The local application and monitor use the same Python package, OS account and persistent volume. Solid arrows show control or data flow. Dotted links show optional paths. The hosted pilot is an alternative installation.

```mermaid
flowchart TD
    Owner["Applicant"] --> UI["Local browser or CLI"]
    UI --> API["FastAPI and shared Python commands"]
    API --> Config["Profile, reviewed settings and credential vault"]
    API --> Slow["Due source scheduler or manual scan"]
    Host["Awake host starts one monitor"] --> Fast["Priority runner and per-provider clocks"]
    Config --> Fast
    Config --> Slow
    Slow --> Broad["Employer adapters and selected feeds"]
    Slow --> Social["Authorized inbox and social inputs"]
    UI --> Import["Link, file or CSV preview"]
    Social --> Leads["Research inbox"]
    Import --> Leads
    Leads --> Verify{"Employer opening confirmed?"}
    Verify -->|No| Hold["Keep lead or dismiss"]
    Verify -->|Yes| Catalog["Normalize, resolve identity and assess"]
    Broad --> Catalog
    Fast --> Snap["Complete employer snapshot and diff"]
    Snap --> Watch[("Watch SQLite, events and reservations")]
    Watch --> Sender["Reserve one alert"]
    Sender -.-> Phone["Private Telegram and receipt"]
    Phone -.-> Watch
    Snap -->|After commit, if enabled| Catalog
    Catalog --> DB[("Owner SQLite, catalog and history")]
    DB --> View["Jobs, evidence and next action"]
    API --> Manager["Manager routes eight specialist tools"]
    Manager --> Slow
    Manager --> View
    View --> Studio["Studio and PDF checks"]
    View -.-> Model["Optional LaTeX and model path"]
    Model -.-> Review
    Studio --> Review{"Exact version reviewed?"}
    Review -->|Revise| Studio
    Review -->|Default| Portal["Applicant submits on portal"]
    Review -->|One Lever form| Lever["Applicant approves one extension attempt"]
    Lever -->|Check employer confirmation| Ledger
    Review -->|Approved for email| Mail["Separate email approval and reservation"]
    Mail -.-> SMTP["SMTP result or reconciliation"]
    Portal --> Ledger["Tracker, inbox and outcomes"]
    SMTP --> Ledger
    Ledger --> DB
    View --> People["Referrals and reviewed outreach"]
    People --> DB
    Ledger -.-> Mirror["Exports, owner digest or Notion"]
    subgraph Hosted["Optional isolated hosted pilot"]
        H["Protected FastAPI or daily cron"] --> Scan["Bounded three-board scan"]
        Scan --> Cloud[("Dedicated libSQL and private Blob")]
    end
```

### 2.2 Component contracts and responsibilities

| Component | When and why | Input → output and communication |
| --- | --- | --- |
| UI, API and CLI | Applicant opens a view, changes preferences or requests work | Browser sends same-origin HTTP forms or JSON. FastAPI handlers and CLI call shared Python functions. Views display stored evidence and receipts. The browser never runs the continuous worker. |
| Settings and account vault | Startup, credential check or change | Load profile, allowed sources and opt-in flags. Supply the selected account only to its adapter. A successful credential check records readiness separately from a successful collection. |
| Scheduler | Determine which sources are due | Compare stored due times, last success, enabled flag and cooldown with the clock. The local collection loop checks every 30 seconds. The monitor has a separate fast clock. |
| Cron / service supervisor | Start a process or trigger a bounded invocation | An OS service starts or restarts the monitor. Hosted cron invokes one authenticated HTTP scan. No local per-employer cron jobs are needed. |
| Runner | Execute a requested scan, review cycle or monitor loop | Claim work, call adapters, record run results and advance scheduling state. A runner can execute many jobs over time. |
| Adapters and SDKs | A source becomes due or the owner previews an import | Fetch allowed data by HTTP, parse a local file, or call a provider library. Emit postings or leads plus a completeness result. An SDK is just a client library, with no scheduling authority. |
| Engine | After parse, recheck or profile change | Pure Python normalizes, computes identity, assesses eligibility, classifies markets and ranks. Database functions persist decisions and reasons. Reuse the same functions in every caller. |
| Queue | A snapshot changes or an approval is granted | Durable rows with state, identity, timing and receipt fields in SQLite. Survive process restarts. In-memory futures hold temporary work only. |
| Dispatcher | A worker slot and eligible item are available | Choose new alerts before changes, check freshness and reserve one item in a short transaction. Application delivery has its own eligibility and permission checks. |
| Workers | Poll, render or deliver outside write transactions | Bounded threads use separate connections. A worker returns success, explicit deferral, failure or an unresolved receipt. A slow draft cannot block polling. |
| Manager and AI tools | Explicit delegation, bounded review cycle or optional tailoring | Manager routes typed inputs to job boards, social research, résumé, application review, cold email and LinkedIn tools. A model may suggest wording or a constrained seniority band. The manager and rules own control flow. |
| Tracker and integrations | Confirmed action, reply, interview or reminder | Append evidence and history. Generate a local export or explicitly enabled owner-only notification or mirror. Caller checks each receipt. |
| Webhook | Future provider-supported push only | No inbound job webhook is required. Continue polling. If implemented later, verify source, deduplicate event IDs and reconcile with full snapshots before changing state. |

### 2.3 Technology and dependencies

- **Python 3.13, FastAPI and Uvicorn** match the repository’s runtime and tests. Use the existing HTML, CSS and JavaScript in `jobfinder/ui/` and the optional browser extension. Retain the local server when a browser closes.
- **SQLite and the local filesystem** provide transactional state and durable private artifacts for a single owner. Use short transactions and existing locks. No message broker, cache cluster or new database is necessary for the first release.
- **Requests / HTTPX and standard library clients** cover employer APIs, optional source APIs, Telegram and SMTP. Optional Crawl4AI and Protego cover approved static pages only. Keep the provider-specific restrictions in each adapter.
- **ReportLab and pypdf** render and inspect Studio PDFs. **openpyxl** exports tracker workbooks. The separate local LaTeX route needs a compiler, an approved master and a configured model provider. Keep it off the monitoring path.
- **Optional integrations** include authorized Gmail, Instagram, Telegram intake, owner WhatsApp summaries, Notion, email and permitted model providers. Enable only the selected integration. The existing hosted option adds Vercel, remote libSQL, private Blob and an encryption key for credentials. No cloud account is required locally.

## 3. End-to-end pipeline

### 3.1 Configure, collect and verify

1. **Start with a private profile.** Save target titles, location preferences, verified skills and professional employment start date. Record the profile used. Recheck stored assessments when rules or the profile change. Use one approved source of résumé facts. Reconcile changes between Studio, the worker file and the optional LaTeX master explicitly. Make the worker’s approved plain-text file available only on its host.
2. **Choose coverage deliberately.** The checked-in monitor registry exposes 93 board IDs at this revision. A registry entry is a candidate source. Start with five editable defaults, subject to allowed cadence. HackerRank and Observe.AI use Greenhouse, G2 uses Ashby, all at one minute. Groww uses Greenhouse and Paytm uses Lever at three minutes. Read actual successes per board. Avoid two schedulers for the same job.
3. **Fetch bounded snapshots.** The priority runner checks due time and platform cooldown. Parse all required pages and validate IDs, titles, URLs, dates and completeness. The first full result and the first after a long gap seed a silent baseline. For standard minute intervals a gap over 24 hours resets the baseline. Discard incomplete results for change detection. A legitimate complete empty result must remain distinct from a failed parse.
4. **Commit the difference.** Compare scoped IDs, normalized title and location, deadline, canonical URL and description digest. First text establishes a reference. Absent text preserves the previous digest. Store changed state and events in the watch transaction. First complete absence disables live delivery, second complete absence records “no longer listed”. Reappearance and deadline expiry are distinct. A change A → B → A is two transitions. Keep both even when only the latest pending notification is useful.
5. **Run slower sources separately.** General discovery can use configured Greenhouse, Lever, Ashby, selected Workday, Oracle and other employer adapters, approved feeds and optional provider searches. The local board schedule defaults to six hours. An enabled collection interval may be 15 minutes to seven days. Static-page selectors use an independent minimum of 15 minutes. Source-specific errors belong in coverage results. Search upstream filters and pagination limit the inventory.
6. **Resolve leads.** A company can join research immediately. Verify the employer, hiring site and job-specific URL before promoting a posting. Preserve the employer’s requisition ID when provided. Keep anonymous agency leads, talent pools, screenshots, logo maps, old openings and funding reports in research. Retain every source link and observation time. Verify the end destination before sharing personal data.

| Input | Intake contract | First durable result |
| --- | --- | --- |
| Public employer board or approved static page | Configured adapter returns complete postings, expiry and source evidence. Check access conditions and rate limits when adding each source. | Board observation and/or catalog record |
| Jobs in BLR, job sites, saved pages or direct links | Preview selected entries. Check original employer URL and ID. A generic careers page can contain multiple openings. | Imported evidence pending verification |
| Personal Gmail, saved email and calendar files | Label-scoped reads under owner grant, local file import or reviewed calendar intake. Minimize retained text. Check account identity before advancing a cursor. | Lead, reply or interview evidence linked after review |
| X | V1 accepts manually supplied links for research. Defer paid API verification, previews and collection to V2. | Verify the underlying employer posting independently. |
| Telegram intake, Instagram | Dedicated owner-forwarded bot posts or permitted hashtag reads. Record query, source and timestamp. | Leads for review. These do not automatically enter the priority alert queue. |
| WhatsApp, LinkedIn, Naukri, Indeed and other boards without a configured feed | Owner supplies a public link, relevant alert or selected export. Keep private chats and session cookies outside the collector. | Link and attribution |
| Company directories, funding and referrals | Group repeated mentions, check the actual employer and review the past week’s news. No automatic vacancy from a funding round. | Watch candidate or action to investigate |

### 3.2 Resolve identity, evaluate fit and notify

7. **Resolve before acting.** Preserve source-scoped IDs for each observation. Prefer corroborated native employer ID plus employer identity, then a recognized unique job URL. Normalize tracking noise only. A publisher’s ID cannot become an employer ID. Different verified IDs sharing a URL remain separate. Similar titles and ambiguous aliases require review. Match bookmarks and prior submissions against all corroborated aliases. The catalog projection and the alert receipt use different identity scopes today. Verify cross-source deduplication with the tests in §7 before promising it for new connectors.
8. **Evaluate deterministically.** Apply the title family, exclusions, seniority distance, mandatory experience, education alternatives, location, restrictions, expiry and evidence rules. Derive experience from the confirmed start date and the evaluation date. Keep the full value for comparisons. Show all reasons. Hard exclusions win over uncertainties. A missing minimum is unknown, with an explicit zero treated separately. A match score sorts candidates and cannot reverse a rejection. Keep the raw record searchable.
9. **Enrich without guessing.** Compare published lower bounds for annual base in the same currency only. Keep equity, total compensation, different periods and screenshot estimates separate. Require a dated source for startup or Fortune 500 labels on the exact entity. Distinguish employer publication, provider update, first local detection, last observation and last successful scan. Never substitute one for another.
10. **Route the fast alert from the committed watch record.** This can happen **before** steps 7–9 finish. Profile scope screens the title, the location and definite eligibility rejections. The broad Bengaluru scope screens title and city only. Neither establishes full eligibility. The worker reserves a recent, live, recognized identity, sends the direct link and known dates through the configured private channel and records the receipt. A separate worker can prepare the job. Mark uncertain work authorization clearly. Recommended personal-alert policy appears below.
11. **Refresh the workspace.** Jobs shows recommendations and All jobs. Show the employer, title, location, observed age, source, explanation and a single next action. Put provenance and detailed evidence in the drawer. Live monitor shows per-board timing and coverage. Keep saved views and theme in the browser. Recheck profile changes against stored records. Keep bookmarks independent of application status.

| Case | Recommended personal feed and notification decision |
| --- | --- |
| Bengaluru backend or SDE role with supported minimum | Prioritize and link to employer. Prepare when the other checks pass. |
| Remote explicitly includes India or unrestricted worldwide | Rank for review. Check residence, employment arrangement and sponsorship separately. |
| Bare “remote”, ambiguous APAC, conflicting hybrid terms or missing minimum | Keep visible with the precise unknown. Default to review in the next digest until the owner chooses an interruption policy. |
| US-only residency or another confirmed geographic conflict | Preserve under the international filter. Suppress a personal India alert. |
| QA, SDET, test automation, closed or expired | Keep outside active personal recommendations. Preserve evidence for audit. |
| Newly funded AI company without a posting | Research and optional introduction only. Count zero openings. |

**Closed in `1a641e0`.** `alert_policy.py` shares the catalog's eligibility rules with the personal alert path at queueing, restart and dispatch. Pending items are re-evaluated when settings change. The explicitly selected broad Bengaluru scope stays separate and labeled. Preserve fast delivery without waiting for PDF creation or an LLM.

### 3.3 Prepare, approve and apply

12. **Capture in parallel.** For enabled capture, reuse the actual successful snapshot. Process up to 15 qualifying changed items per board pass. Save the job even if no master exists. Auto-draft only a complete, current, eligible, unambiguous posting with a verified master and no existing version or tracking conflict. Keep prior work on retry. A failed render is a visible Studio task.
13. **Produce evidence.** Studio selects supported lines, retains source and parent versions, compares terms against the job description and checks the rendered PDF in reading order. Verify page count, glyph support and contact text. Put only relevant terms shared by the posting, approved draft and visible extracted PDF in keyword metadata. Show unsupported terms as gaps. Keyword coverage does not establish skill depth. Any altered content requires review again.
14. **Optional AI path.** Default to deterministic matching and local Studio. When explicitly enabled, a seniority classifier may return only `NEW_GRAD`, `ZERO_TO_TWO`, `TWO_TO_FOUR`, `FOUR_PLUS`, `SENIOR` or `UNKNOWN` for relevant ambiguous text. Ignore invalid output and prefer review. Never accept model-only evidence for a send. The screening specialist uses only approved résumé excerpts. With explicit permission for one question, the configured provider can select a line number from up to five matching excerpts. The separate local tailoring path may use an approved provider and LaTeX. Preserve the six guard results for fabrication, structure, length, page count, extracted text and résumé parsing. Block unsafe drafts and require human review of the file. Never let the model set years, pay, authorization, legal answers, recipients or application state.
15. **Choose exactly one delivery route.** Reopen the official listing. Validate the same job, absence of an existing submission, the current version and any conflicting employer change. Show the applicant the actual destination and PDF.

| Route | Required action and resulting evidence |
| --- | --- |
| Level 3 portal, default | Preview supported contact fields on the matching employer page. Keep consent, screening, sensitive answers, attachment selection and Submit with the applicant. Log the actual submission afterward. Opening a portal creates no submission. |
| One-time Lever submission, optional | On a supported local Lever application, the applicant answers questions, chooses consent and attaches the exact approved PDF. The extension previews the completed form, requires a separate confirmation and rechecks the form and file before one attempt. Treat the attempt as pending until the applicant checks the employer result. Do not retry a pending attempt. |
| Reviewed application email | Only a supported, full employer posting with verified instructions can nominate a destination. Require the owner’s SMTP setup, reviewed preview and explicit confirmation. Save Message-ID and receipt. SMTP acceptance is transport evidence. It does not prove recruiter review. |
| Level 4 queued email, optional | Local owner enables a sender and daily cap of 1–20. Authorize one exact job, recipient, sender, subject, body and approved PDF for under 24 hours. Require an eligible active observation under 24 hours old and a fresh profile check. Worker rechecks the packet and prior receipts at reservation. A matching committed edit, removal, expiry or relisting since observation or authorization blocks delivery. Missing history supplies no new evidence. Hold and ask for a fresh check if uncertain. No silent renewal. |
| Stop or disputed delivery | Stop holds queued work. Reservations already in flight cannot be recalled. Reserved attempts consume the UTC-day cap, including refusals and uncertainty. Freeze ambiguous outcomes until the applicant verifies the exact provider receipt. |

### 3.4 Track, follow up and learn

16. **Record evidence once.** Log source and employer URLs, actual timestamp, channel, receipt, submitted PDF and optional consented answers against the correct job. Exclude credentials, government IDs and sensitive screening data. The tracker cannot see later edits made on another website. Allow users to remove stored answers. Review replies and assessment or interview evidence against the correct application before changing a stage.
17. **Coordinate relationships.** Keep one private contact history per relevant relationship. Before any approach, check past introductions, the role, agency representation and duplicate-submission risk. Draft a short note with one specific reason, a supported work example and a clear request. Native LinkedIn sending stays manual. A separate, explicitly reviewed cold email creates an outreach receipt. Contacting a person never counts as applying.
18. **Review daily and weekly.** Inbox brings together due follow-ups, replies, interview events, unresolved receipts and failing sources. Preview owner digests before enabling a single chosen route. Export Excel or CSV or enable a reviewed private Notion mirror. Each week compare verified opportunities, unique submitted applications, human replies and interviews by source and exact résumé version. Attribute each application to one recorded submission source, retain other discovery touches separately and report unknowns.

**Manager execution.** One review cycle runs due job-board work, then enabled social research, then at most one selected-vacancy step. Stop on failure, missing input or human review. Persist request ID, inputs, specialist result and next action. Resuming after interruption must not duplicate work. Keep agency coordination in research and relationships until an explicit client and representation workflow is needed.

## 4. Data model and state transitions

### 4.1 Storage boundaries in the current implementation

Use one owner per installation. The local dashboard, CLI and persistent workers must use the same checkout and OS account. Give a collaborator an empty database with fixtures. Keep the owner's ledger, PDFs, private configuration and keys out of Git.

| Store | Owns | Access and recovery |
| --- | --- | --- |
| `data/jobfinder.db` | Applications, jobs, research, scheduled collection, drafts, contacts, approvals and receipts | Use `jobfinder/store.py` for main sessions. It enables foreign keys and initializes the core schema. Feature modules create their own tables on demand. |
| `data/priority-watch.db` | Board snapshots, continuous monitor, alert queue and observation history | Use `watch.py`, `monitor_state.py` and `monitor_changes.py`. The local monitor takes an exclusive writer lock on a separate `monitor-lock.db`. A lock file's existence does not prove a worker is running. |
| OS-user connector directory | `connections.sqlite3` with `identity_key` and per-provider `accounts`, `probes`, `checks` | Resolve via `connector_vault.directory()`. Windows uses DPAPI. POSIX connector settings rely on owner-only file access. Back up the separate POSIX `application-answers.key` away from the ledger. Changing checkout or user can break access. |
| Hosted mode, when selected | One remote libSQL primary. Core tables retain their names. Watch's three `priority_*` tables and connector tables use `jf_watch_` and `jf_vault_` prefixes respectively. | Access through `database.py`. Missing credentials must fail closed. Continuous Monitor uses local SQLite only. Local and hosted ledgers have no implicit replication. |

Store application and observation timestamps as UTC ISO text in the main records. Preserve integer Unix seconds for schedule and monitor times and date-only follow-ups. Keep the employer's publication time, first observation, last successful observation and last attempt separate. Leave missing dates unknown.

### 4.2 Existing table contracts

The following are the fields a caller needs to use or preserve. Numeric record IDs are integers, fingerprints and catalog IDs are text, money and scores are numeric, structured snapshots are JSON text and file bytes are BLOBs. Composite keys are shown in parentheses. Use the existing schema constructors for exact DDL.

| Domain | Tables, logical relationships and indexes |
| --- | --- |
| Vacancy | `market_catalog` retains the broad feed. `jobs` holds personal assessments. Each has its own `id` primary key and unique `fingerprint`. Both record source, company, title, location, URL, `req_id`, description, summary flag, dates, workplace type and pay evidence. `jobs` adds `identity_url`, `status`, `fit_score`, `fit_reasons`, `eligibility`, `eligibility_reasons` and `assessed_at`. Index status, descending fit, identity URL and eligibility separately as in `store.py`. |
| Provenance | `vacancy_source_history(fingerprint, company, source, url)` stores posting ID and observation bounds. `catalog.py` joins the two feeds by fingerprint, fills missing details and projects verified aliases through `vacancy_identity.py`. Use its text `catalog_id` for `catalog_bookmarks`, Studio and workflow. Never join the two tables by numeric ID. |
| Research | `research_employers` has unique `name_key`. `research_signals` has unique URL, kind, title, company, publication and review state. `research_signal_sources(signal_id, source)`, `research_catalog_links(signal_id, catalog_id)` and `private_opening_evidence(signal_id, role_key)` reference the signal. One page can carry several roles. Reimport preserves review state. |
| Scheduling | `workbench_runs` records scan ID, start, finish, state, coverage, counts, mail and funding results. `funding_refresh` tracks last success per source. `collection_schedules` has one row per source with enabled flag, interval, scope value, generation, cursor, cursor owner, failures, next due and active run. `collection_runs` stores one receipt per attempt, retaining the latest 200 plus unfinished runs. |
| Coordination | `workflow_runs` keeps the last command per job key. `agent_review_cycles` stores the plan and completed result by request UUID. `agent_team_runs` stores each specialist's receipt. `agent_screening_requests` retains a digest and résumé version and line references for retries. Reuse the original cycle ID and its deterministic specialist IDs on retry. Reject reuse against another vacancy. |
| Résumé and form preparation | `resume_versions` has an integer ID, self-referencing `parent_id`, unique `request_hash`, `job_key`, `source_json`, master, JD, draft, terms, creation and approval time. Index `(job_key,id)`. `autofill_profile` is keyed by field and `autofill_prepared` by catalog ID. |
| Application | `applications.id` identifies an attempt. Nullable `job_id` references `jobs.id` for discovered roles. Preserve company, role, output references, model and guard metadata, coverage, channel, outcome, `applied_at`, first response, response kind and résumé version. Index job ID and outcome separately. Several prepared drafts can refer to the same job. |
| Submission proof | `tracker_details.app` and `tracker_answers.app` each reference one application. Details retain posting, receipt, filename, file digest and follow-up. `tracker_files(sha, content)` deduplicates PDFs by SHA-256, up to 10 MiB per submitted copy. Optional encrypted answers are limited to 40 fields and 64 KiB and excluded from exports. `tracker_history` indexes `(app,id)`. `mail_imports` has unique message key and content digest to prevent repeat imports. |
| Relationships | `relationship_contacts` has version, stage and due date. `relationship_history` indexes `(contact,id)`. `outreach_log` optionally references a job. `outreach_events` records its history. `outreach_vacancies` maps log ID to indexed catalog key. `outreach_email_receipts` uses a message fingerprint and unique ticket. `outreach_smtp_attempts` keys attempts by Message-ID and uniquely constrains ticket. |
| Portal attempts | `portal_attempts` binds a prepared Lever attempt to a job, target, version, PDF hash, contact hash and expiry. A reservation adds the form digest and tracker ID. A pending attempt needs an employer result check before resolution. |
| Application email | Singleton `approval_policy` holds sender and daily cap. `approval_queue` freezes the reviewed request and records authorization, state and attempted packet. A partial unique index allows one queued item per job. `application_email_receipts.app` references an application with unique Message-ID, state, recipient, posting, version and file digest. |
| Owner notifications and mirrors | `owner_digest` reserves a day. `owner_digest_items(job_id, bucket, assessed_at)` ties each delivered assessment to a day. `whatsapp_digest` reserves a day independently. `telegram_daily_start` freezes the legacy floor and `telegram_daily_items` records the last delivered assessment per job. `notion_identity`, `notion_sync_items(target, item_key)` and `notion_sync_result` track ledger identity, remote pages and sync status. |
| Hosting only | `hosted_owner_state` stores settings by name. `hosted_intake_previews` uses expiring token hashes. `hosted_tasks` uses name, owner, expiry and payload. `hosted_scan_lease` fences the current run by token. `hosted_scan_sources(run_id, source)` records coverage. `hosted_artifacts` maps references to unique private Blob paths, sizes and hashes. `jf_operation_locks(name, owner, acquired_at)` guards external actions. |

### 4.3 Identity, writes and replay

1. **Vacancies.** Reuse `JobPosting.fingerprint` in `discover/base.py`. Prefer scoped employer posting ID or a recognized board URL. Preserve job-specific query parameters. Keep publisher IDs scoped to their source. The fallback hash of normalized company, title and location can collide. Require review for conflicting evidence. Never retarget an existing submission using similarity alone. Preserve first seen, refresh last seen, and prefer the employer's record over a syndicated copy.
2. **Classification.** Persist `eligible`, `needs_eyeball` or `rejected` and the reasons independently of workflow status. Exclude expired, archived, closed, withdrawn and superseded historical jobs from active recommendations. A bookmark, a lead and an application are separate facts.
3. **Scheduled collection.** Claim due work under a short `BEGIN IMMEDIATE` transaction. Commit before fetching. Recheck generation and account identity on completion. Only `ok` advances a private cursor. A `partial` batch can save valid leads while preserving the cursor for replay. A new lock holder marks the abandoned active run `interrupted`. A changed scope invalidates old offsets.
4. **Studio.** Hash the job, base version, master, JD and draft together. An identical retry returns the existing row. A different edit against a stale parent returns HTTP 409. Approval requires the latest reviewed version and unchanged posting evidence.
5. **Tracker.** Reuse an existing tracked posting where unambiguous. Commit submission time, channel, optional PDF, consented answers and history together. Reject a duplicate submission for the same linked job or a pending email attempt. Count a record as sent if `applied_at` exists or its legacy outcome is beyond `prepared`. Support `applied`, `screen`, `interview`, `offer`, `rejected`, `ghosted` and `withdrawn`. The outcome trigger logs changes and clears reminders on the final four. Outreach alone never counts as a submission.
6. **Delivery.** Application authorization goes from `queued` to `held` or `reserved`. Read the final outcome from the linked receipt. Accepted, refused, uncertain and accepted-but-needing-review outcomes differ. Keep an unresolved attempt blocked until the owner verifies the provider receipt. An expired scan lease may be reclaimed. A hosted external operation lock requires checking the original worker and releasing the exact owner token.

### 4.4 Local monitor and recovery

- `priority_boards(board)` tracks `last_ok` and `next_poll`. `priority_limits(platform)` tracks cooldown. `monitor_state` and `monitor_options` are singletons. `monitor_sources` stores enabled boards, intervals and failures.
- `priority_posts(board, ident)` is both snapshot and queue, indexed by `(state,live,first_seen)`. Seed a silent baseline. Reserve fresh live `ready` or permitted `undated` rows by writing `uncertain` and a `monitor_receipts` row in one transaction. Its primary key is the alert identity, with an additional unique board and posting pair. Acceptance records `sent`. A known deferral restores eligibility and writes `monitor_retries(board,ident)`. Unknown acceptance remains blocked.
- `monitor_history(board,ident)` counts consecutive complete misses and stores the description digest. The first miss suppresses live delivery. The second can produce a removal event. Failed snapshots never count. `monitor_events` records edits, deadline changes, removals and relistings with indexes on `(status,due)`, `(board,ident,id)` and `(board,detected)`.
- `priority_captures(board,ident)` links draft preparation to main job and version IDs using a digest. These are logical references across two databases. Recheck posting identity after restore. Replay interrupted captures only from a still-qualifying live observation.

### 4.5 Recommended migration and release guard

Retain the existing additive migrations. Back up both databases with writers paused, preserve private files and keys separately, and restore into an isolated checkout. Use `PRAGMA table_info` before adding columns, recheck under the write lock, backfill verified values only, create dependent indexes last and commit. Run migrations twice on a legacy fixture. Verify unchanged application IDs, digest values, row counts, `PRAGMA integrity_check` and `PRAGMA foreign_key_check`. Roll back using a verified snapshot with dispatch disabled until later external receipts are reconciled.

**One delivery gap remains.** The legacy `jf.py daily --send` Telegram brief writes its receipt after provider acceptance. A crash can duplicate the next brief. Keep this route in preview for unattended use. If enabled later, add a singleton pending-brief table with a unique attempt ID, digest, exact assessment keys and reservation time. Reserve before I/O, finalize the printed items and clear the pending row atomically on success, and require explicit reconciliation after an ambiguous result. The existing monitor already protects its own alert path.

## 5. Production readiness

### 5.1 Failure handling and timeouts

Existing budgets are implementation limits. They do not guarantee wall-clock completion or upstream availability.

| Failure | Existing behavior and required operator response |
| --- | --- |
| Slow or malformed priority board | Direct requests use 15 s connect and 20 s read timeouts, 24 MiB total and a 60 s elapsed check across requests and chunks. Elapsed checks are cooperative. Redirects, malformed pages, incomplete pagination or conflicting duplicate IDs fail the snapshot. Keep the last complete one. |
| Provider 429 or repeated failure | Honor platform cooldown and Retry-After. Monitor backs off by the board interval times powers of two, limiting the multiplier to 64 and delay to one hour before other cooldowns. General collection starts failed retries at five minutes, doubles up to the normal interval with a bounded exponent, and defers a busy scan five minutes. Do not hot-loop. |
| Private feed partially saved or account changed | Preserve valid leads, retain the last committed cursor on partial failure and replay idempotently. Discard stale generation or account results. Reauthorize a revoked account with the applicant. Other feeds continue. |
| Telegram receipt missing | Direct HTTPS timeout is 15 s. Explicit refusals can defer with backoff and shared cooldown. Ambiguous response, 5xx or loss after reservation leaves an uncertain attempt. Inspect the private chat. Never clear all receipts on restart. |
| Email timeout or uncertain receipt | SMTP uses a 20 s socket timeout. Reserve before sending, record provider result, block blind resend. Reconcile with the exact Message-ID and recipient. A known refusal is visible for review. Never turn a timeout into a successful submission. |
| Model or compiler failure | Local Studio remains available. Keep the optional path bounded to its configured attempts and timeouts. Current tailoring maximum is three attempts, ICA chat timeout 300 s and LaTeX limits 600 s for first setup and 120 s thereafter. Never retry an unsafe claim into an approved version. |
| Disk full, busy database, clock skew or corrupt file | Keep the previous commit. Suppress external actions without durable reservations. Stop writers, check disk, time synchronization and integrity, then retry safe reads. Restore a verified backup for corruption. Treat future dates and missing keys as exceptions. |
| Hosted function interruption | 3 s connect, 6 s read, 35 s network budget, 210 s run budget, 240 s fenced scan lease, 300 s configured ceiling. An expired token cannot commit over a newer owner. An operation lock protecting an external action needs manual reconciliation. |

### 5.2 Concurrency and recovery

- Run one priority monitor per owner database. Retire legacy priority schedules first. The process holds a SQLite writer lock on a separate lock database. A second process must fail to start. Use one connection per thread and reserve with a conditional state transition. Release the write transaction before any provider request. Never hold the ledger lock while waiting for a person.
- Current limits are four concurrent source polls, one per provider or static host, one Studio thread, one alert thread and at most two optional service threads. The runner keeps only the latest complete pending snapshot per board while Studio is busy. New matches precede change notices. Prioritize India without claiming every fast alert meets the full profile.
- Require a successful source observation within the longer of ten minutes or two intervals for new alerts. Apply the 24-hour detection and known publication windows and deadline check. Undated observations must remain labeled. Keep the shared two-second post-send cooldown and five-minute per-job change spacing. A preview-to-live switch may release recent pending matches. Inspect pending items before switching.
- A restart reloads database rows, settings and cooldowns. On a still-live qualifying observation, replay unfinished capture with the existing job key. An already reviewed version must survive. After an outage that resets a baseline, run a broad comparison for missed roles. A posting may appear and disappear entirely between polls.
- Guarantee one local reservation per recognized identity. An external provider may accept immediately before a crash. The safe result is a held item requiring reconciliation. No local transaction can promise exactly-once delivery at that boundary.

**Telegram recovery.** Stop the running worker, inspect the private chat and list ambiguous attempts. Use only the matching resolution for a verified outcome. Replace uppercase placeholders with returned identifiers. Leave the item untouched if evidence is inconclusive.

```sh
python -m jobfinder.monitor uncertain
# Use exactly one matching resolution when supported by evidence.
python -m jobfinder.monitor resolve BOARD IDENT accepted
python -m jobfinder.monitor resolve BOARD IDENT unsent
python -m jobfinder.monitor resolve-change EVENT_ID accepted
python -m jobfinder.monitor resolve-change EVENT_ID dismiss
```

### 5.3 Operations, privacy and recovery drill

**Monitor now.** Read `python -m jobfinder.monitor status`, `health`, `/monitor`, `/api/brief` and collection receipts. The heartbeat is written roughly every ten seconds. Over 90 seconds is stale. A source is late after two intervals even when the worker is healthy. Separate missing baseline, late source, quota block, parse failure, draft failure and uncertain delivery. For unattended use, configure an independent check outside the host and a second notification path. `JF_OUTAGE_URL` sends a data-free signal to a check-in service while feeds are current. Test loss of the whole host.

**Recommended measurements.** Log UTC time, run ID, pseudonymous source ID, stage, duration, outcome class, row counts, retry time and queue age. Never log raw provider responses, secrets, mail bodies, applicant text, answers or token-bearing URLs. Track the following by source. Use UTC internally and explicit time zones on screen.

| Signal | Calculation and interpretation |
| --- | --- |
| Coverage | Enabled boards with a recent successful snapshot divided by enabled boards. Show missing boards and zero denominators separately. |
| Speed | First detection to accepted alert and to first reviewable draft. Report median, p95, missing values and failures. Only calculate publication or visibility delay with trusted timestamps. |
| Correctness | Count duplicate accepted alerts per canonical job, sampled missed roles, false personal alerts, duplicate attempts blocked and unresolved outcomes. Exclude change alerts from the new-job count. |
| Value | Per application cohort, count unique submissions, human replies and interviews. Divide by submitted applications in that cohort. Show observation window, sample size and unknown source/version. |
| Cost | Count actual board requests, throttles, model calls, tokens, paid lookups, messaging events, storage and host usage. Keep cost per eligible new role and per submitted application separate. |

**Protect the workspace.** Local HTTP has no user login. Bind loopback only. Validate host and origin on writes. Run as an unprivileged owner on an encrypted volume. Scope connected accounts to the minimum needed. Gmail read consent can exceed the selected label. Use a dedicated personal account where appropriate. Treat every link, imported document, job description and email as untrusted data. Validate scheme, destination, role identity, length and file type. Never let imported text change instructions, grant access, run code or trigger outbound messages. Keep real settings, keys, databases, contacts, raw exports, masters, application files and backups out of Git and previews. Confirm deletion and retention rules before storing answers. Never send an applicant’s résumé to an unapproved external model.

**Recommended backup and rollback runbook.** `python -m jobfinder.backup create` automates step 2 for both databases and the private files that Git ignores. `restore BACKUP --into FOLDER` checks the copy, refuses to replace existing data and sets alerts to preview. Both leave out `.env`, saved logins and the answer key. Preserve those separately.

1. Disable sends and schedules, stop the monitor and server and record outstanding reservations privately. Preserve any unresolved external attempt. Record the code revision, time, schema state and backup owner.
2. Use SQLite’s backup API for both databases on the same paused installation. Preserve private configuration, original source files, required local artifacts, credential store and matching key material separately under encryption. Retain Windows account context or plan to reconnect. In hosted mode also preserve the matching private objects, database snapshot and key.
3. Restore into an isolated checkout with outbound actions disabled and no production account tokens. Verify integrity, foreign keys, record counts, last successful checks, an approved PDF hash and an encrypted-answer fixture. Confirm a replay adds zero duplicate applications.
4. Reconcile events after the backup cutoff against external receipts before enabling a sender. Never roll back an already sent message. If the release fails, restore the previous tested code with its consistent data snapshot. Re-run preview and authorize exactly one monitor. Record the recovery time and data gap.

## 6. Implementation plan

### 6.1 Keep the repository layout

| Path relative to the repository root | Responsibility and change rule |
| --- | --- |
| `app.py`, `jf.py`, `jobfinder/web.py`, `jobfinder/ui/` | Hosted entry, CLI, HTTP routing and screens. Keep views thin. Put reusable rules in Python. |
| `jobfinder/config.py`, `profile.py`, `connector_setup.py`, `connector_vault.py` | Runtime settings, private profile, grants and probes. Module filenames below are relative to `jobfinder/` unless otherwise shown. |
| `discover/`, `source_catalog.py`, `collection.py`, `leads.py`, `inbox_sources.py`, `intake_web.py` | Source adapters, consent, review and schedules. New adapters return normalized evidence and explicit errors. |
| `watch.py`, `monitor.py`, `monitor_state.py`, `monitor_changes.py`, `monitor_delivery.py`, `priority_prepare.py` | Timers, snapshots, changes, reservations, Telegram and asynchronous Studio capture. |
| `store.py`, `database.py`, `catalog.py`, `vacancy_identity.py`, `eligibility.py`, `market.py`, `scoring.py` | Persistence, source lineage, identity, deterministic assessment and rankings. |
| `agent_team.py`, `agent_cycle.py`, `workflow_agent.py`, `advisor.py` | Bounded delegation, readiness, recommendations and next actions. |
| `resume_workspace.py`, `tailor.py`, `guards.py`, `pdfmeta.py`, `autofill.py`, `tools/apply-assist/` | Version approval, optional model workflow, rendering and form assistance. |
| `approvals.py`, `application_email.py`, `outreach.py`, `referrals.py`, `tracker*.py`, `work_inbox.py` | Permissions, delivery, relationship history and outcomes. |
| `workbench.py`, `mail_digest.py`, `connections.py`, `hosted_*.py`, `vercel.json` | Scheduled brief, optional integrations and isolated hosted runtime. |
| `data/targets/`, `examples/`, `resources/`, `tests/`, `tools/` | Public runtime registry, examples, offline research data, fixtures and service helpers. Resource CSVs are passive inputs. |

### 6.2 Existing interface contracts

The workspace uses FastAPI at `http://127.0.0.1:8765` by default. Keep the browser on the same origin. For JSON writes send `Content-Type: application/json`, matching `Origin` and `X-RoleTrail: local`. Tracker forms use `X-RoleTrail: tracker`. These headers supplement host and origin checks. They do not authenticate a user. Keep hosted routes behind the protected deployment. Success is normally HTTP 200. Handle 400 for invalid host or tracker input, 403 for access denial, 404 for missing resources, 409 for conflicts, 413 for size limits, 415 for unsupported bodies, 422 for validation and 503 for unavailable services. Read `detail`, `error` or `reason` as applicable. Check business state even after HTTP success.

**Use the right key.** Catalog `id` is an opaque string. URL-encode it in paths. Numeric discovery job IDs, résumé versions, tracker IDs, research signal IDs and the employer’s own posting ID are distinct. Never derive one from another.

| Action | Request | Returned data and handling |
| --- | --- | --- |
| Check runtime | `GET /api/health` | `status`, `storage`, `collection` after a database query. Check `GET /api/brief` for scan coverage, priorities and follow-ups. Health alone cannot show a stalled monitor. |
| Set preferences | `POST /profile` form with newline-separated `target_titles`, `locations`, optional `skills`, `years_experience_start` (YYYY-MM-DD) | 303 on save. `POST /profile/recheck` returns HTML after reassessment, 409 on scan contention. |
| Scan | `POST /api/find` form, optional `min_score` (55 default) | Local `{"started":true}` launches a thread. Poll `GET /api/task/find` for `state`, `found`, `unique`, `new`, `notes`. The score selector filters saved results. Inspect coverage even when done. A busy scan returns 409. |
| Run hosted scan | Hosted `POST /api/find` or `GET /api/cron/collect` with cron Bearer secret on the latter | Awaits completion. Inspect `completed`, `scan_state` (`ok` or `partial`), `run_id`, `successful`, `failures` and `new`. Cron rejects invalid authorization with 401. Failed scans return 503. |
| Schedule collection | `GET /api/collection`, local `POST /api/collection/{source}` with `enabled`, `interval_minutes` (15–10,080), optional `value` | Returns schedule status. Hosted schedule edits return 422. Separate local `GET /api/monitor/settings` provides `revision`, `boards` in minutes, `scope`, `delivery`, `prepare`, `change_alerts`. POST just these six fields to the same path. Reload on 409. |
| Import research | `POST /api/intake/preview` with `source`, `value`, and `live:true` for provider calls | Returns `token`, `items`, `more`. After review, `POST /api/intake/save` with the token and unique zero-based `indices` returns `added`, `skipped`. Preview expires after 15 minutes. Repeat preview after 409 or local restart. |
| Record an employer snapshot | Use `GET /api/research` → `signals`. `POST /api/research/signals/{item}/opening` with `url`, `company`, `title`, `location`, optional `requirements`, `confirmed:true` | Returns `added`, `catalog_id`. A conflicting posting returns 409. Unsupported employer URLs return 422. |
| Browse and save | `GET /api/catalog/jobs` accepts `view` (`for_you` or `all`), `q`, `preset`, `saved`, `offset`, `limit` (1–100) | Returns `jobs`, `total`, `facets` and paging fields. `GET /api/catalog/jobs/{id}` returns `job` with provenance. `POST /api/catalog/jobs/{id}/bookmark` with `{"saved":true}` or `false` returns updated detail without changing submission state. |
| Delegate | `POST /api/agent/team/run` with UUID `request_id`, `agent`, optional `job`. Use `/api/agent/team/cycle` without `agent` for a bounded plan. | Run returns `status`, `summary`, `href`. Cycle returns `steps`, `stop_reason`, `next_href`, `finished`. Retry the same operation with the original UUID. Reusing it for different inputs conflicts. |
| Find screening evidence | `POST /api/agent/team/run` with `agent=screening`, UUID `request_id`, `job`, approved `version`, `question` and optional local `use_ai` | The result includes `answer` only when approved evidence exists. Review before copying. No AI calls run through the review cycle. |
| Prepare and approve | `POST /api/resume/versions` with `job`, `master`, `jd`, optional `draft`, latest `base_id` or null initially | Returns `id`, `before`, `after`, `missing`, `evidence`, `pdf_problem`. POST `{"reviewed":true}` to `/api/resume/versions/{version}/approve`. Refresh on 409. GET `/api/resume/versions/{version}/download/pdf` after approval. Legacy form `POST /api/tailor` returns 422 hosted. |
| Assist with form entry | `POST /api/autofill/packet` with `job` | Returns `schema`, `target`, `values`, `job`, `expires_at` in epoch milliseconds. Expires in ten minutes. The applicant submits the employer form. |
| Approve one Lever form | Local `POST /api/autofill/portal-prepare` returns a packet for the selected `job`. The extension uses `/api/autofill/portal-reserve` only after a separate review and explicit approval. | Check `/api/autofill/portal-status` in Autofill and use `/api/autofill/portal-resolve` after checking the employer result. A reservation alone never proves submission. |
| Record submission | `POST /api/tracker/from-catalog` form with `catalog_key` returns `id`. After actual submission, POST multipart to `/api/tracker/{app}/sent` with `at`, `channel`, optional `receipt`, `source=upload` and exact `pdf` for an uploaded copy | Returns `id`. For stage changes POST `kind=stage`, `value`, `expected` to `/api/tracker/{app}/action`. Stale expected stage returns 400. Download via `GET /api/tracker/export.xlsx`. |

**Separate email contracts.** POST `job` to `/api/application-email/preview` for a verified employer email route and current approved PDF. Review recipient, text, attachment hash and version. With application SMTP enabled, POST `job`, `preview_id` and `confirmed:true` to either `/api/application-email/send` for immediate delivery or `/api/approvals/authorize` for a local one-use queue entry after `/api/approvals/enable` with `sender`, `daily_cap` (1–20) and `confirmed:true`. A queued ID is only authorization. Check `GET /api/approvals`. POST `id` to `/api/approvals/hold` before reservation or use `/api/approvals/stop` to hold outstanding queued work. Reconcile uncertain application receipts using provider evidence and `/api/application-email/confirm-acceptance` with `app`, `message_id`, `provider_confirmed:true`.

For separate outreach, POST `recipient`, `subject`, `body`, `company`, `role` and optional `catalog_key` to `/api/outreach/email/preview`. Resubmit the same content plus returned `ticket` and `confirmed:true` to `/api/outreach/email/send` only after review. Both send routes return `status` and `message_id`. Never retry an ambiguous outcome automatically.

**Local smoke examples.** The third request previews a synthetic link without fetching the posting or saving a lead.

```sh
base=http://127.0.0.1:8765
curl -fsS "$base/api/health"
curl -fsS "$base/api/catalog/jobs?view=all&limit=5&offset=0"
curl -fsS "$base/api/intake/preview" -H "Origin: $base" \
  -H 'X-RoleTrail: local' -H 'Content-Type: application/json' \
  --data '{"source":"links","value":"https://job-boards.greenhouse.io/example/jobs/123456"}'
```

CLI equivalents include `python jf.py find --no-classify` for live collection, `python jf.py regate` for offline reassessment and `python -m jobfinder.monitor status` for worker state. `python jf.py apply JOB_ID` prepares a résumé. It does not submit a form. Use `python jf.py --help` for remaining commands. For HTTP, start with `jobfinder/web.py` and its registered routers. `/openapi.json` omits some controls and manually parsed request bodies.

### 6.3 Local setup and configuration

Use a clean checkout and Python 3.13. These commands install dependencies, verify preview settings and open the local workspace. No provider key is needed. On Windows use the supplied launcher after cloning or use the commands below.

```sh
git clone --branch balaji --single-branch https://github.com/Balaji91221/Job-pipeline.git RoleTrail
cd RoleTrail
python3.13 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m jobfinder.monitor check --preview
python jf.py serve
```

```powershell
git clone --branch balaji --single-branch https://github.com/Balaji91221/Job-pipeline.git RoleTrail
Set-Location RoleTrail
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m jobfinder.monitor check --preview
.\.venv\Scripts\python.exe jf.py serve
```

Open the printed loopback URL, normally `http://127.0.0.1:8765`. Use the same Python executable from a second terminal. Enter preferences and open **Live monitor → Edit coverage**. For the first network test, use this explicit configuration in ignored `private/monitor.json` or the equivalent settings on screen.

```json
{
  "boards": {
    "greenhouse:hackerrank": 1,
    "greenhouse:observeai": 1,
    "ashby:g2": 1,
    "greenhouse:groww": 3,
    "lever:paytm": 3
  },
  "scope": "profile",
  "delivery": "preview",
  "prepare": true,
  "change_alerts": false
}
```

Keep `prepare` true so that roles held back from alerts are still saved to All jobs. With `false`, the monitor records them only in its own history.

**Offline handoff check.** Run these commands in the activated environment using a new private database. Repeat both imports. The first pass should add 1,298 employers and 29 historical observations on 28 pages with zero skips. The second should add zero. These imports create research records only, away from the normal dashboard database.

```sh
python -c "from pathlib import Path; Path('private').mkdir(exist_ok=True)"
python -m jobfinder.leads --db private/resource-review.sqlite import resources/companies.csv
python -m jobfinder.leads --db private/resource-review.sqlite import resources/historical-openings.csv
```

**Run once without sending.** The first command below checks the configuration. The next contacts permitted sources and records local state for currently due boards. To stay offline use only the configuration check and the [resource replay](resources/README.md). For sustained checks start one continuous preview. Use a separate terminal to inspect status. Stop with Ctrl+C.

```sh
python -m jobfinder.monitor check --preview
python -m jobfinder.monitor run --once --preview
python -m jobfinder.monitor status
python -m jobfinder.monitor run --preview
```

| Capability | Local configuration and activation |
| --- | --- |
| Profile | `private/search-profile.json` via Preferences. Advanced defaults in ignored `jobfinder.yml`. `JF_EXPERIENCE_START` overrides the saved start date. Set optional `JF_ANNUAL_BASE_INR` and `JF_ANNUAL_BASE_USD` only after the applicant chooses floors. Keep pay unknown otherwise. |
| Coverage | Restart after changes. Direct boards accept 1–1,440 minutes, with at most 120 boards and pages combined. Install `requirements-crawler.txt` only for reviewed static pages in `private/crawl-pages.json`. Leave disabled until the selectors and source permission are verified. |
| Broad and social | Enable individual schedules in the dashboard. The local server checks due work. For a headless deployment use `python -m jobfinder.collection --worker` in place of the server’s schedule owner. `--due` is a single pass. The monitor’s `--with-collection` flag only checks enabled private sources each minute, respecting their own intervals. Avoid redundant scheduler ownership. |
| Priority capture | Keep `prepare` true to save matched jobs. Drafts need a master. Use UTF-8 `private/priority-master.txt` under 45,000 characters, one fact per line, achievement bullets prefixed with a dash and space. Without a master, review the captured job manually. Preview suppresses Telegram but can still save jobs and drafts. |
| Alerts | Configure `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` privately. Confirm the owner’s destination before `python -m jobfinder.monitor test-alert`, which sends one real test. Switch to `delivery: telegram`, restart without `--preview` and verify a real receipt. `auto` can send when credentials exist. Keep change alerts optional. |
| Mail and external writes | Use the private account setup or ignored `.env` from `.env.example`. Set `JF_SMTP_HOST`, port, TLS, user, password and owner email as required. Keep `JF_APPLICATION_SMTP_ENABLED` and `JF_OUTREACH_SMTP_ENABLED` false until independently approved. Keep Notion and WhatsApp switches off by default. |
| Model workflow | Optional personal provider credentials or an explicitly permitted ICA configuration, `JF_MASTER_TEX` and the local compiler. Validate provider availability and data-sharing permission separately. Never make public discovery depend on this. |

**Real application switch.** Only after all email acceptance gates pass, the owner may start `python -m jobfinder.monitor run --with-applications`. The flag processes at most one queued authorization per minute. It is independent of the Telegram delivery setting. Both optional worker flags are rejected with CLI `--preview` or `--once`. Never add them to the initial service.

### 6.4 Hosted alternative

Use the repository root and `app.py`. Require verified sign-in on every preview and production URL. Set `JF_HOSTED=1`, `JF_AUTH_MODE=vercel`, `JF_VERCEL_PROTECTION=all` and only exact additional HTTPS origins in `JF_ALLOWED_ORIGINS` when needed. Provide a separate database and private object store per environment using `TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN`, `BLOB_READ_WRITE_TOKEN`, an independent Fernet `JF_CREDENTIALS_KEY` and a random `CRON_SECRET` of at least 32 characters. These settings describe application expectations. The platform access control must be configured and tested separately.

The checked-in cron expression `30 1 * * *` requests a daily scan at 01:30 UTC, nominally 07:00 IST. Hosted manual and scheduled scans await the same three sources, HackerRank, Observe.AI and G2. No continuous monitor, local extension, desktop OAuth, legacy LaTeX or Level 4 worker runs here. Leave SMTP disabled on hosted deployments as a release policy. Confirm preview isolation, signed-out denial, invalid cron rejection, a successful bounded scan, private download checks and persistence after redeploy. Never substitute a temporary directory for durable user state.

## 7. Testing strategy

Run from the root in a clean local environment. Use temporary databases, synthetic profiles and postings, a fixed clock and fake providers. The project blocks external network calls in its ordinary tests. Keep live smoke checks outside that suite with isolated accounts. Do not change existing tests to hide regressions.

```sh
python -m pip install ruff==0.17.6
python -m ruff check
python -m pytest tests/ -q -rs
node --test tools/apply-assist/tests/*.mjs
```

On Linux CI install `requirements-crawler.txt` together with `requirements.txt`, install Playwright for browser fixtures and set `CHROMIUM` to an available Chrome-compatible executable. Run Windows-specific launcher and scheduler cases on Windows. Exercise the optional hosted integration only against a disposable test database.

| Layer | Scenarios and fixture | Pass condition |
| --- | --- | --- |
| Unit | `test_eligibility.py`, `test_vacancy_identity.py`, `test_resume_keywords.py`. Exact experience boundary, degree alternative, QA variant, ambiguous remote, regional restrictions, mixed pay, title collisions, URL aliases, missing dates. | Deterministic verdict and reason. No model-only approval. Two different employer IDs survive. |
| Integration | `test_research_leads.py`, `test_collection.py`, `test_collection_to_application.py`. Replay both bundled import files twice. Change an account while a fetch is running. | Second import adds zero. No job application, alert or schedule is created by import. A stale cursor cannot overwrite newer state. |
| Monitor | `test_monitor*.py`. Baseline → new → same → edit → partial → absent → absent → relisted. Add 429, delayed pagination, missing text and a slow render. | Silent baseline, one new-alert reservation, retained digest, no false removal, two complete misses, relisting evidence and independent polling. |
| Concurrency | Two worker starts, two editors on the same parent, two identical cycle requests and two claimants for one email. | Exactly one worker lock, stale edit rejected, replay returns the same result, one reserved attempt. Revalidate after changing the profile or posting. |
| PDF and forms | `test_resume_workspace.py`, `test_workflow_to_autofill.py`, extension tests. Unsupported glyph, overflow, missing word, changed order, target mismatch and expired packet. | Invalid files cannot pass as verified. Unsupported fields remain untouched. Autofill alone cannot submit. One Lever attempt requires a separate review and approval. |
| Delivery fault injection | `test_monitor_delivery.py`, `test_approvals.py`, `test_application_email.py` and `test_outreach_delivery.py`. Kill after reservation, after provider acceptance and before receipt commit. Change recipient, sender, PDF, posting, cap or time. | No unapproved send or automatic duplicate. Ambiguous attempts stay held. An expired or changed authorization requires a new review. |
| End to end | Synthetic board + pasted link + duplicate alert email → verified employer → eligible draft → approval → form preview → simulated confirmation → stage change → export → restart. | One resolved vacancy with lineage, one application, exact PDF digest, correct dates and reminder. No sensitive answers in the export. Test saved views at phone and desktop widths, keyboard navigation and theme changes. |
| Disaster recovery | Interrupted writer, invalid backup key, corrupt PDF, host reboot, loss of network, missed heartbeat and obsolete hosted scan token. | No silent empty account, stale write or external attempt. Demonstrate a clean restore with sends disabled. Escalate missing evidence. |

**Regression added in `tests/test_alert_policy.py`.** Simulate an SDE I title from a priority board that says “Remote, US residents only”. Verify retention in All jobs and zero personal India notifications. Change the location to India under the same ID and check that the new eligibility decision becomes visible without a second application. Test the same policy at initial classification and just before dispatch.

## 8. Architecture review

| Principle | Keep now | Avoid or defer and why |
| --- | --- | --- |
| KISS | One checkout, dashboard process, priority process, existing local stores and optional service supervisor | Per-site daemons, broker, Redis, Kubernetes and a second web stack add failure modes for a single applicant. |
| YAGNI | Bounded polling, manual verification, private tracker and simple exports | Multi-tenant SaaS, unattended browser submission, new webhook endpoints, vector search and mobile clients have no release dependency. |
| DRY | Reuse source normalization, employer identity, profile rules, version hashes, approval checks and receipts. Use the catalog projection for all views. | Avoid parallel eligibility logic in JavaScript, a new spreadsheet as the authoritative tracker, or a scoring path per specialist. |
| Separation of concerns | Combine scheduler, runner and dispatch loops in the existing process. Keep polling, rendering and delivery on independent bounded execution paths. | Do not collapse approval and delivery, contact and submission, source success and worker heartbeat, or employer facts and AI suggestions. |
| Applied AI | Use exact matching, date math, source checks, templates and complete approved bullets first. Skip calls when inputs are absent or unchanged. | No LLM for fetching, deduplication, permissions, numerical gates, retries or sending. Add model work only if a reviewed comparison improves quality. |
| Cost and latency | Five default intervals imply about 5,280 **board checks** per uninterrupted day before cooldowns. Count actual requests separately because pagination adds requests. Cache unchanged work, tune slower sources and measure recall before expanding. | Do not poll every research URL each minute. Avoid duplicate daily schedules, paid enrichment for unverified leads and repeated PDF generation. No paid service is required for offline validation. |

**Preserve two local databases for this release.** Combining them would require migration, contention testing and recovery of cross-database references. The existing split isolates frequent polling. Reconcile capture by stable identity. Revisit only if measured lock delays or inconsistent restores justify the work.

**Scale triggers.** Consider a transactional outbox with versioned events if independent consumers or delivery backlog exceed measured budgets. Add authenticated provider push only when a source offers it and snapshot polling misses material opportunities. Require real per-user authorization, tenant-scoped keys and data isolation before sharing an online service. Do not share one owner’s database with a second applicant.

## 9. Final recommendation and release gates

### 9.1 Smallest production topology

Use the existing local HTTP application with its due-source loop and one separately supervised priority worker on one persistent host. Keep the browser and review process optional while the worker is running. The responsibility table in §2.2 and the following two diagrams define the target release.

```mermaid
flowchart TD
    A["Applicant and reviewed leads"] --> B["Local UI and source scheduler"]
    C["Permitted employer feeds"] --> B
    C --> W["One priority monitor"]
    W --> Q[("Watch DB and alert queue")]
    Q -.->|One reservation| T["Private Telegram"]
    W -->|Capture| D[("Owner ledger and private files")]
    B --> D
    D --> F["Review fit, résumé and destination"]
    F -->|Manual| P["Applicant submits on portal"]
    F -.->|Approve one Lever form| L["Extension rechecks and requests submission"]
    L -->|Applicant verifies result| H
    F -.->|Opt in| E["One-use email authorization"]
    E -.->|Monitor rechecks and reserves| M["Employer-directed email"]
    P --> H["Tracker and next action"]
    M -->|Receipt or hold| H
```

**Execution sequence.** The order within each parallel path is significant. Failures return to review without creating a new authorization.

```mermaid
sequenceDiagram
    actor A as Applicant
    participant UI as Dashboard
    participant W as Local monitor
    participant B as Employer board
    participant D as Local stores
    participant T as Telegram
    participant S as Email provider
    A->>UI: Save profile, coverage and permissions
    UI->>D: Commit settings and revision
    A->>W: Start one worker
    loop Each permitted due time
        W->>B: Fetch complete listing snapshot
        alt Failure or partial response
            W->>D: Record failure and next retry, retain prior evidence
        else First snapshot without usable history or after long gap
            W->>D: Seed silent baseline if no usable history
        else New matching identity
            W->>D: Commit observation and pending state
            par Alert when enabled and eligible
                W->>D: Reserve identity before network I/O
                W->>T: Send one employer link
                T-->>W: Acceptance, refusal or no acknowledgement
                W->>D: Record delivered, deferred or held
            and Prepare when permitted
                W->>D: Resolve identity, assess and save
                W->>D: Save unapproved version or review reason
            end
        end
    end
    A->>UI: Review evidence and exact résumé
    UI->>D: Approve current version only
    alt Level 3 portal
        A->>B: Complete official application manually
        A->>UI: Record confirmation, date and actual file
        UI->>D: Persist application and follow-up
    else Applicant-approved Lever form
        A->>UI: Review the completed form and approve one attempt
        UI->>D: Reserve this form, destination and approved PDF
        UI->>B: Extension rechecks and requests submission once
        A->>UI: Verify the employer result before resolving
        UI->>D: Record confirmation or hold an uncertain attempt
    else Authorized Level 4 email
        A->>UI: Confirm one recipient, message and PDF
        UI->>D: Queue expiring permission
        W->>D: Recheck and reserve under write lock
        alt All checks pass
            W->>S: One message with fixed Message-ID
            S-->>W: Receipt or uncertain outcome
            W->>D: Persist result and hold ambiguity
        else Stale or conflicting evidence
            W->>D: Hold for manual review
        end
    end
    D-->>UI: History, next action and source results
```

### 9.2 Implementation roadmap in execution order

Start with the baseline. Keep passing behavior and implement a change only when a required case fails or an operational capability is absent. Record evidence for each gate in the release review. IDs map to [workflows](resources/workflows.csv).

| Task | Depends on | Work and accountable area | Acceptance gate |
| --- | --- | --- | --- |
| T0 · Establish baseline | None | Release engineer runs §6.3 and §7 on a clean clone. Inspect the resource index and replay the two CSV imports in isolation. | Dashboard opens without keys, counts match, no sends, no private files staged. |
| T1 · Confirm identity and coverage | T0 | Discovery engineer validates board tenant, permissions, canonical ID, pagination and provenance. Use five starter boards and test duplicate sources. | Two successful complete checks on each enabled board or an explicit coverage failure. Conflicting IDs cannot merge. |
| T2 · Correct alert routing (done, `1a641e0`) | T1 | Domain engineer shares deterministic work-location checks across personal views and alert dispatch. Add the §7 regression. Keep uncertain and broad scopes explicit. | QA and restricted roles receive zero personal India alerts. Each qualifying recognized identity receives at most one accepted new alert. |
| T3 · Prove worker recovery | T2 | Operator tests P06, P16 and P21–P26 with fake delivery, then one owner-approved test. Configure backup restore and independent health checks for unattended use. | Restart, outage, missing acknowledgement, 429 and two missed snapshots pass. A stopped host is detected independently. |
| T4 · Prove preparation | T1, T2 | Application engineer verifies P17 and P27–P30. Run a slow render and a stale version race. | Alert path remains available. Only supported, reviewable files pass. Record draft timing and reasons for holds. |
| T5 · Close the application loop | T3, T4 | Product engineer runs Level 3, R7–R9, source history, tracking and export. Review both screen sizes and the manager’s stop conditions. | One controlled submission record with its exact file, no duplicated work after restart, accurate follow-up and export. This is the first releasable pilot. |
| T6 · Optional routes | T5 and per-channel authorization | Enable each social source and owner digest independently. Exercise reviewed mail before Level 4. Keep daily Telegram P48 in preview until §4.5 is handled. | Every enabled route has its own account, failure test, destination check and receipt. Disabled routes cause zero network writes. |
| T7 · Evaluate | T5 and pilot data | Review weekly, then compare two weeks of outcomes. Add employers only where allowed and useful. Decide whether the separate hosted option or additional automation is justified. | Publish aggregate coverage, misses, latency, applications and interview counts with denominators. No unsupported performance claims. |

**Deferred backlog.** P52–P60 were proposals in the earlier map. Run the backup, outage and quality checks operationally now where applicable. Expand their automation later. Preserve recruiter and agency referrals as research until representation rules are defined. A future agency step must capture client identity or disclosure status, vacancy ID, consent, submission date and evidence. Block duplicate direct submission when an agency has already applied. Defer social instant alerts, event infrastructure, unattended portal submissions and interview packet generation.

### 9.3 Production deployment checklist

- [ ] Pin the reviewed commit and tested dependency set. Reproduce installation, offline checks, lint, Windows and Linux results. Explain each skipped test. Verify no raw applicant data or credentials are tracked.
- [ ] Confirm one owner, a persistent encrypted disk, correct clock, loopback access, minimal process privileges, correct checkout and no legacy duplicate tasks. Use the provided Windows launcher, the Linux user service or the macOS service in [the host guide](docs/monitor-no-docker.md). Verify restart after logout and reboot.
- [ ] Restore both databases and matching keys in isolation. Confirm hashes, profile, queued work and a synthetic tracker record. Ensure senders are disabled throughout the drill.
- [ ] Baseline in preview first. Confirm coverage, stale indicators and permission for the configured intervals. Compare employer and observed dates. Review undated and changed jobs.
- [ ] Verify the intended alert recipient and one test receipt. Simulate ambiguous delivery, provider downtime and host loss. Check that late or failed boards are visible even while the worker heartbeat is healthy.
- [ ] Review one supported draft, invalid PDF, expired form packet, failed delivery and simulated submission. Confirm exact evidence, no leaked answers and no portal submission without separate approval. Verify that a changed form or PDF blocks the optional Lever attempt.
- [ ] If Level 4 is requested, require a separately enabled local policy, tested cap, stop and expiry, stale-event check, duplicate suppression and receipt recovery. Leave disabled otherwise.
- [ ] For hosted mode, pass §6.4 access and persistence tests before loading real data. Keep production secrets away from branch previews.
- [ ] Document who watches failures and how to roll back. Any unapproved delivery, duplicate external attempt, missing backup or exposed private data blocks rollout of the affected feature.

### 9.4 Open decisions

| Decision | Safe starting point |
| --- | --- |
| Which five employers and polling rates matter most? | Use the five preview defaults only where permitted. Change according to observed relevant openings. |
| What is strong compensation? | Leave thresholds unset until the applicant supplies annual base floors per currency. |
| Interrupt on ambiguous remote roles? | Recommend digest and review first. Confirm before enabling personal instant notifications. |
| Which host, accounts and delivery channels are approved? | Local preview, Level 3 and no real sends. Select an always-on private host before relying on continuous checks. |
| How long should answers and application files be retained? What downtime or data loss is acceptable? | Keep answer retention off. Agree backup cadence, recovery targets and deletion procedure before unattended use. |
| Who may represent the applicant through an agency? Is a shared service needed? | Verify each introduction manually. Give every collaborator a separate installation. |

**First engineering action.** Run T0, then add the restrictive-location regression in §7 before expanding coverage. This validates the highest-risk distinction in the pilot, whether a quickly discovered job actually deserves the applicant’s attention.
