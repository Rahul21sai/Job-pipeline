# RoleTrail · Monitoring and application architecture

**Design decision · 12 December 2026**

Keep one persistent worker close to its private data. Let it find changes, commit them and notify you while a separate task assesses the role and prepares an application. The browser is the place to review exceptions and act. It can be closed during monitoring.

The diagrams describe the included Graphite & Cobalt source. Sections 01–08 cover implemented behavior and its limits, including optional features. Section 05 uses fictional times to explain latency. Sections 09–10 describe the recommended production design. No live deployment, uptime or provider connection is implied.

## 01 · From opening to interview

**In the build**

Your target is a shorter path from a relevant opening to a well-prepared application. Find Bengaluru engineering roles and international roles that can hire in India. Keep SDE, backend, platform and applied or agentic AI high in your personal queue.

```mermaid
flowchart TD
    A["Employer boards and approved pages"] --> B["Scheduled checks"]
    B --> C["Compare complete snapshots"]
    C --> D[("Posting history and pending alerts")]
    D --> E["Telegram if enabled"]
    C -->|Optional capture| F["Job catalog and fit review"]
    G["Social and mail leads"] --> H["Verify employer link"]
    H -->|Reviewed intake| F
    F --> I["Résumé and application review"]
    I --> J["Level 3 · Portal handoff"]
    I --> K["Level 4 · Authorized email"]
    J -->|Record submission| L[("Application history")]
    K -->|Record outcome| L
    L --> M["Replies, interviews and follow-ups"]
```

**Why the split matters.** A new posting can reach your phone while the résumé is still being prepared. A broken PDF export should leave the alert available. A social post can start an investigation without making an unverified employer claim.

**The trading analogy.** A watchlist chooses employers. A poll is a snapshot. A relevant difference becomes a signal. The alert worker routes that signal. Approval rules limit actions, and receipts preserve what happened. Most boards only expose periodic snapshots. A posting can appear and disappear between checks.

**The user interface.** Open Live monitor for coverage and delays, Jobs for evidence, Résumé studio for the exact file, Approvals for permission, and Applications for the timeline. Inbox and Relationships connect replies and recruiter conversations to the next action. Search with Ctrl+K or ⌘K. Stitch informs the design at development time. The worker can run without a Stitch account.

## 02 · Source coverage

**In the build**

One-minute checks are a deliberate priority for selected employers. Keep a second, slower path for broad discovery. Check official sources before acting on a forwarded post.

```mermaid
flowchart TD
    A["Direct ATS feeds"] --> B["Priority scheduler"]
    C["Reviewed static pages"] --> B
    B --> D[("Watch history")]
    B -->|Capture on| E[("Job catalog")]
    F["Broader employer collection"] --> E
    G["Gmail, Instagram and Telegram"] --> H["Scheduled intake"]
    I["Public LinkedIn or WhatsApp links"] --> J["Owner import"]
    H --> K["Research inbox"]
    J --> K
    K -->|Verify and import| E
```

| Source | Cadence and boundary |
| --- | --- |
| Greenhouse, Ashby and Lever | The source picker has 93 configured IDs. HackerRank, Observe.AI and G2 default to one minute. Groww and Paytm default to three. These are targets. Live availability needs a successful check. |
| Other career pages | Explicitly reviewed static pages use optional extraction rules and a minimum of 15 minutes. The broader catalog is separate from the priority list. A company in a spreadsheet is only a lead until connected. |
| Gmail and Instagram | Opt in to a specific Gmail label or accessible hashtags. Schedules have a 15-minute minimum. Coverage depends on account grants. |
| Telegram, LinkedIn and WhatsApp | Owner-forwarded bot messages and selected link imports preserve leads. Intake is separate from your alert destination. There is no continuous reader for private groups or unrestricted social timelines. |

**Set the scope.** Use Bengaluru tech for broad city discovery across levels, including roles outside your personal target. A listing labeled only “India” may be missed. Use Saved profile for a narrower title filter. Select one priority scope per worker. Use saved job views for finer comparisons.

**Scheduling.** The worker checks enabled collection schedules about once per minute with `--with-collection`. A check for due work does not fetch each source every minute. The local web process can also run enabled schedules, using shared claims and cursors. Saving coverage takes effect on worker restart.

## 03 · How a change becomes an event

**In the build**

The worker records an observation only after it can validate the response. A timeout is evidence about the feed. It says nothing about whether the employer closed a job.

```mermaid
flowchart TD
    A["Claim due source"] --> B{"Complete response?"}
    B -->|No| C["Keep last good data and back off"]
    C -->|Next permitted check| A
    B -->|Yes| D{"First check or long gap?"}
    D -->|Yes| E["Save silent baseline"]
    D -->|No| F["Compare posting IDs and fields"]
    F --> G["New qualifying role"]
    F --> H["Edit, expiry or relisting"]
    F --> I{"Missing twice?"}
    I -->|Once| J["Pause actions and recheck"]
    I -->|Twice| K["Record disappearance"]
    G --> L[("Commit snapshot and decisions")]
    H --> L
    K --> L
    J --> L
```

**Scheduling and load.** Up to four fetches can run in parallel. A provider or custom host gets one active poll at a time and a pause between requests. A 429 imposes a shared cooldown. Failed checks increase delay. A long gap normally means more than the greater of 24 hours and two intervals. A silent reset avoids replaying a backlog, at the cost of possible missed openings.

**Identity and edits.** Board plus native ID, or a supported URL fallback, identifies the observation. Titles alone cannot identify a vacancy. Compare title, location, deadline, canonical URL and normalized description hash for matching roles. An unchanged observation advances the last success without an alert. With capture off, the monitor can still compare descriptions and discards the full text after use. The first available text sets a reference. Absent text preserves the previous hash.

**Missing and back again.** One complete miss hides the action. Two complete misses create a disappearance event. A failed request between them does not increment the count. A later return can generate a relisting. A disappeared listing still needs employer confirmation before treating it as closed.

**Source files** · `jobfinder/monitor.py`, `watch.py`, `monitor_changes.py` and `monitor_state.py`.

## 04 · Alert delivery and recovery

**In the build**

New opportunities take priority over edits. Before calling Telegram, the worker reserves the item on disk. A crash or lost response leaves evidence to inspect when the worker restarts.

```mermaid
flowchart TD
    A["New match"] --> C{"Eligible for delivery?"}
    B["Change to a previously sent role"] -->|Changes enabled| C
    C -->|No| D["Wait, expire or keep local"]
    C -->|Yes| E["Reserve before sending"]
    E --> F{"Telegram outcome"}
    F -->|Accepted| G["Store confirmation time"]
    F -->|Definite refusal| H["Back off and retry when due"]
    H --> C
    F -->|Unknown| I["Hold for reconciliation"]
    I --> J["Check private chat and resolve"]
```

**Freshness and deduplication.** New alerts require a live matching job, recent detection, valid deadline, enabled source and recent successful check. Where a publication time exists, it must fall within the last day. Undated listings retain their uncertainty. A shared identity receipt prevents duplicate sends for recognized matches. Cross-source identity can remain ambiguous.

**Noise controls.** Change alerts are off by default. Only jobs already marked sent can generate them. A newer change replaces a pending change for the same posting. Accepted changes are spaced at least five minutes apart per posting. New sends and changes share a chat cooldown of at least two seconds after completion. Bursts take time to drain.

**If the response is lost.** Stop the worker, compare its uncertain records with your Telegram chat and resolve only what you can confirm. A timeout after transmission may mean a message arrived. Automatic replay could double-send. Confirmation records acceptance or manual reconciliation. It cannot establish that a person read the message.

**Source files** · `jobfinder/monitor_state.py` reserves new messages. `monitor_changes.py` reserves changes. `monitor_delivery.py` classifies provider responses.

## 05 · A minute on the clock

**Illustrative example · IST**

Imagine a Bengaluru backend role that appears just after a clean check. These times explain the arithmetic. They are fictional and do not represent measured service performance.

```mermaid
sequenceDiagram
    participant E as Employer
    participant W as Worker
    participant D as Local history
    participant T as Telegram
    W->>E: 09:00:00 · Scheduled check
    E-->>W: No new role
    Note over E: 09:00:12 · Role published
    W->>E: 09:01:00 · Next check
    E-->>W: 09:01:03 · Role visible
    W->>D: Save detection and queue
    W->>D: Reserve eligible alert
    W->>T: 09:01:04 · Send
    T-->>W: 09:01:06 · Accepted
    W->>D: Save receipt
```

**What you see.** The employer says 09:00:12. RoleTrail detects the job at 09:01:03, a gap of 51 seconds. Confirmation arrives three seconds later. The publication-to-confirmation gap is 54 seconds. The phone can display it later. Omit the first gap if the employer supplies no usable publication time.

**Now add a failure.** Suppose the 09:02 check receives HTTP 429 with a three-minute wait. Keep the prior observation, display the failure and respect the cooldown. Just after 09:03:03 the one-minute board becomes late. If successful checks at 09:05 and 09:06 both omit the ID, only the second confirms disappearance. Other providers can continue.

**Read each clock on its own.** The worker writes a heartbeat roughly every ten seconds. A heartbeat older than 90 seconds is stale. The local monitor page can refresh about every 30 seconds while visible. A board shows late after two of its configured intervals. This is a display warning. The delivery check uses its own maximum age of the greater of ten minutes and two intervals.

**What to measure next.** Track the 95th percentile of detection delay by source only where publication time is reliable. Report the share of jobs without that timestamp alongside it. Measure automated acceptance separately from manual reconciliation, then inspect queue age and missed polls to find bottlenecks.

## 06 · Eligibility and résumé evidence

**In the build**

An alert means “worth inspecting.” The job drawer must explain whether you can apply from Bengaluru, which requirements you meet and which ones need checking.

```mermaid
flowchart TD
    A["Captured employer listing"] --> B["Check identity and requirements"]
    C["Profile and evidence"] --> B
    B --> D{"Eligibility evidence"}
    D -->|Conflict| E["Keep reason in catalog"]
    D -->|Incomplete| F["Review missing facts"]
    D -->|Match| G["Prioritize in personal view"]
    G --> H["Draft with verified experience"]
    H --> I["Export and read back PDF"]
    I --> J{"Does the evidence match?"}
    J -->|Revise| H
    J -->|Yes| K["Owner reviews exact version"]
```

**Ranking decisions.** Keep broad discovery separate from For you. Check mandatory years, work location, seniority and explicit country restrictions before skill overlap. A US company may hire in India. “Remote” alone leaves a question. A US-only requirement is a constraint. Use reviewed evidence for startup, Fortune 500 and pay filters. Unknown compensation stays unknown.

**Preparation.** Optional capture processes up to 15 qualifying items per pass. Studio can draft when a suitable job and a verified master résumé are available. The alert worker never waits on an AI call. Match JD terms to real work, preserve the visible text and verify the exported PDF by reading it back. Metadata can describe visible, supported terms. Hidden keyword stuffing provides no reliable basis for predicting shortlisting.

**Agent team.** The manager can delegate to job boards, social research, résumé, application, cold email and LinkedIn tools. A review cycle works on due intake and at most one selected-vacancy step. Missing evidence or permission returns a decision to you. A prepared note or opened profile is not counted as outreach.

**Source files** · `jobfinder/priority_prepare.py`, `catalog.py`, `eligibility.py`, `resume_workspace.py` and `workflow_agent.py`.

## 07 · Approval and submission

**In the build**

Use Level 3 for portals and cases needing judgment. Level 4 can handle explicitly authorized application email when the employer directs applicants to a verified address. This distinction defines what you can safely delegate.

```mermaid
flowchart TD
    A["Reviewed role and approved PDF"] --> B{"Application channel"}
    B -->|Level 3| C["Review supported form fields"]
    C --> D["You submit on employer portal"]
    D --> E["Record actual submission"]
    B -->|Level 4| F["Authorize exact email and file"]
    F --> G{"Still valid at reservation?"}
    G -->|No| H["Hold for fresh review"]
    G -->|Yes| I["Reserve and attempt SMTP once"]
    I --> J{"Acknowledged?"}
    J -->|Accepted| K["Save acceptance receipt"]
    J -->|Refused or unclear| L["Inspect delivery history"]
    E --> M[("Application record")]
    K --> M
```

**Level 3.** Review the destination and every field. Handle employer screening and consent on the portal. Record the actual channel, date, confirmation and PDF used. Dragging a card into a new stage or opening a form cannot prove submission.

**Level 4.** Requires a supported eligible employer instruction, enabled local SMTP, a chosen sender, an enabled policy, an approved PDF, explicit packet authorization and a running `--with-applications` worker. Both the listing observation and authorization must be under 24 hours old. The limit is configurable from 1 to 20 per UTC day. The worker checks at most one item per minute. A paused queue cannot recall an attempt already reserved.

**New change check.** A matching edit, confirmed disappearance, passed deadline or relisting at or after the earlier of observation and authorization blocks the packet. Same-second ties require a later refresh. Suppose you authorize at 11:10 and the monitor records revised qualifications at 11:11. If the worker has yet to reserve the email, it must return to review.

**Limits.** This check reads committed history for the matching primary Greenhouse, Lever or Ashby board and employer identity. An unreadable existing watch database blocks supported sends. Missing history, unknown identities, other aliases, unwatched roles and changes after reservation are outside its coverage. There is no live employer recheck in this step. SMTP acceptance does not prove an interview or a human reply.

## 08 · Data and privacy boundaries

**In the build**

A single owner uses the browser and worker on the same host. Preserve both private stores and their matching keys. Each answers a different question when a recruiter replies.

```mermaid
flowchart TD
    A["Owner browser"] --> B["Local FastAPI workspace"]
    B -->|Read monitor| C[("priority-watch.db")]
    B -->|Review and record| D[("jobfinder.db")]
    E["One monitor process"] -->|Checks and receipts| C
    E -->|Optional capture| D
    D --> F["Versioned files and submission copies"]
    G["Private settings and keys"] --> B
    G --> E
    H["Separate hosted workspace"] --> I[("Hosted libSQL")]
```

| Question | Where to look |
| --- | --- |
| Was the job visible and did it change? | `priority-watch.db` holds enabled sources, last success, first sightings, hashes, pending jobs, material events, attempts and alert receipts. `monitor-lock.db` prevents a second worker on the same local disk. |
| What did I send and where? | `jobfinder.db` holds jobs, versions, approvals, receipts, stages and relationships. In Applications, keep the original lead link, employer URL, submitted file or explicit missing-file status, submission time, channel, reference and follow-up. A content hash identifies the saved file. |
| Which answers did I use? | Save selected, verified answers with consent. Retained answers are encrypted separately. Edits made on another website are not captured automatically. Omit credentials, identification numbers and sensitive responses. |
| How do I resume a conversation? | Use Inbox for recorded responses, interviews, failures and due actions. Follow the company or recruiter link in Relationships. Keep a drafted reply distinct from an actual message. |

**Browser and hosting.** The local app uses loopback access on a trusted device. The hosted workspace has a separate database and owner access. The configured Vercel collection schedule is 01:30 UTC, or 07:00 IST daily. It has no automatic mirror of the local monitor. A hosted dashboard refresh cannot restart your local worker.

**What you supply privately.** Public-board preview needs no provider key. Phone alerts use a Telegram bot token and destination chat ID. Optional sources use their own grants. Level 4 requires personal SMTP settings. Use the account setup screen or private host configuration. Keep passwords, tokens, cookies and enterprise credentials out of chat and source control.

## 09 · Always-on deployment

**Recommended deployment · additional work**

For continuous monitoring when the IBM laptop is asleep, choose one approved, always-on private host. Keep the browser as your control surface. The design uses the existing Python worker and disk-backed state without Docker.

```mermaid
flowchart TD
    A["Your browser"] --> B["Authenticated private access"]
    B --> C["FastAPI on loopback"]
    C --> D[("Private databases and files")]
    E["Service manager"] --> F["Single monitor worker"]
    F --> D
    F -->|Authorized requests| G["Employer and social sources"]
    F -->|Enabled only| H["Telegram or SMTP"]
    F -.->|Health signal| I["Independent watchdog"]
    I -->|Stale or absent| J["Separate incident channel"]
    D -.-> K["Encrypted backup and restore test"]
```

**Available today.** The supplied Linux user service can run the worker in preview. Verify startup after logout and reboot. On a permitted Windows device use `Start RoleTrail.cmd` and the address printed by its terminal. The launcher tries 8765, then 8766, then a free loopback port. Keep the same project path for existing data. A second checkout has separate storage.

**Start with observation only.** Run these from the installed project in PowerShell. A preview still fetches selected public sources and writes local observations. Leave capture and optional delivery off for the first checks.

```powershell
.\.venv\Scripts\python.exe -m jobfinder.monitor check --preview
.\.venv\Scripts\python.exe -m jobfinder.monitor run --preview
```

**To provision separately.** Add private authenticated access appropriate to the host, plus an independent watchdog and tested backups. Never publish the unauthenticated local port. Store only timestamps, source IDs and counts in health signals. A watchdog on the failed machine cannot warn you that the entire machine is down. Validate what happens when alerts are unreachable too.

**Operational handoff.** Start with one sender in preview. Check each source twice. Verify timeouts keep the last good data. Confirm the Telegram destination before enabling delivery. Turn on capture with a reviewed master, then validate Level 3. Keep Level 4 disabled until you have reviewed the sender, daily cap, recipient rules and recovery procedure. See `docs/monitor-no-docker.md` for service setup.

## 10 · Scaling the event pipeline

**Proposed extension**

Build this only when measured delay, independent devices or multiple workspaces justify it. Keep the same identity rules, owner decisions and delivery evidence. The current single-owner release needs no external message broker.

```mermaid
flowchart TD
    A["Scheduled snapshots"] --> C["Normalize and validate"]
    B["Verified push where supported"] --> C
    C --> D[("Commit version and event together")]
    D --> E["Route pending events"]
    E --> F["Priority notifications"]
    E --> G["Eligibility and drafting"]
    E --> H["Coverage and delay metrics"]
    G --> I["Owner approval and fresh check"]
    I --> J["Authorized action"]
    F --> K[("Delivery receipts")]
    J --> K
    K --> L["Reconcile ambiguous results"]
```

**1 · One change, one identity.** Assign a stable source and listing ID, an increasing observation version, an event kind and a unique event ID. Keep provider publication time nullable. Persist detected time, prior and current fingerprints, provenance and run ID. Detect an A → B → A edit as two real transitions. A content hash alone loses this distinction.

**2 · Commit before routing.** In one transaction write the new version and a pending event to an outbox. Route after commit using short leases. Enforce uniqueness on workspace, event and destination. Retry confirmed pre-send failures with bounded delay and jitter. Hold unknown outcomes for reconciliation. Keep application authorization outside replay so replay cannot grant a new send.

**3 · Recover missed events.** Accept signed or otherwise verified push only where supported. Reject duplicate provider events and reconcile them against periodic complete snapshots. Track cursors per source, quarantine invalid records and prevent older responses from overwriting newer observations. Keep private candidate data out of shared public posting records.

**4 · Prove readiness.** Measure coverage against the enabled list. Alert independently on missed heartbeats, repeated late sources, aged alerts and unresolved submissions. Test host loss, rate limits, duplicate messages, stale approvals and a restore from backup with all senders disabled. Report genuine outcomes before promising an alert-time target.

**Design references and scope.** The earlier RoleTrail architecture, supplied Graphite & Cobalt brief, prior conversations, archived Stitch review and included source informed these decisions. The current shared conversation and signed-in Stitch canvas could not be independently reopened. The screenshot shows setup and a masked key. The key remains private. The graphs are original technical diagrams and show no live account data.
