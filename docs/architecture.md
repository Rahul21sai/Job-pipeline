# RoleTrail | System architecture and delivery plan

**Goal** — Give one early-career software or AI engineer a short, credible queue of jobs they can act on each day. A useful result has a direct posting, an explanation of fit, an honest account of uncertainty and a practical next step. Judge the system by interviews per verified application and time to find a worthwhile opening.

See the [product mind map, review findings and proposed shared service](product-design.md). The implementation today serves a single applicant per installation.

See the [implemented collector, identity, account and résumé architecture](collection-architecture.md) for component boundaries, diagrams, failure behavior and a reproducible pilot.

See the [workflow agent and form autofill architecture](workflow-agent.md) for the connection from a vacancy and approved résumé to an employer form and the application ledger.

## One role from discovery to interview

Imagine a founder posts a hiring link on X, a job alert arrives by mail, and the same opening appears on a company board.

1. The inbox keeps the public link as a lead. Neither social popularity nor a funding announcement establishes a vacancy.
2. The employer adapter finds a specific opening. It records its source ID and URL, where available, and keeps the employer's date separate from when RoleTrail saw it. Several roles can share a careers page.
3. The screening rules check role family, seniority, contract, residence and explicit experience. A missing country on a remote listing requires a check. A testing title is excluded even if it contains “software engineer”.
4. The advisor shows relevant evidence, unresolved questions and the application history. You can compare two résumé texts using the same set of terms. Matching words show coverage only. For every added term, identify a project, your contribution and an outcome you could explain in an interview.
5. When you choose a job, the résumé workflow can produce a PDF from a private master and a personal model account. Check the visible text and page count, review the file, then apply on the employer’s site. Prepare outreach using one role-specific proof point and a single question.
6. Record the submission with the actual date, channel and résumé. Use follow-ups for overdue replies. Confirm interview times before importing them. A private Notion view can track progress and Excel provides a portable snapshot.

## Runtime

The local product is one FastAPI application with a Python command line and a SQLite database. The scheduler runs bounded commands on the same machine. This keeps the application usable without a cloud deployment and gives every workflow one place to record what happened. Splitting these operations into separately deployed services would add credentials, network failure modes and reconciliation work for one user's queue.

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
