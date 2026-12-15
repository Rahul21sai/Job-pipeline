# RoleTrail V1 workflow architecture

[All 60 workflows](workflow-catalog.md) · [Activate source monitoring](source-coverage.md#first-activation) · [Source review](resource-review/README.md) · [Architecture index](architecture.md)

RoleTrail serves one applicant per local installation. Its public collection paths feed the job catalog. Personal evidence, communication, approval and application history stay in a separate workflow. The [workflow catalog](workflow-catalog.md) gives each P01–P60 entry its trigger, code path, output and recovery action. The IDs below point to that catalog.

## 1. From a source to an opening

```mermaid
flowchart TD
    R["Company records and public site register"] --> M["Resolve employer and board identity"]
    M --> B["Employer boards and due portal feeds"]
    M --> W["Public careers page watch"]
    W --> I["Page index and candidate links"]
    I --> S["Search everything"]
    I --> V{"Confirm employer, role and posting?"}
    V -->|No| H["Review, restrict or retry"]
    V -->|Yes| F["Verified posting snapshot"]
    F --> C["Shared job importer"]
    B --> C
    C --> D["Normalize URLs, match vacancy and check deadlines"]
    D --> K[("Local market catalog and job records")]
    K --> O["Fresh openings"]
    K --> P["Eligibility and personal ranking"]
    K --> S
    K --> A["Company matches"]
    A --> T["Source health"]
    B --> T
    H --> T
    W --> T
```

**Inputs · P04–P08, P14–P20, P52–P54.** [Company rows](../resources/companies.csv) may include aliases and shared links. The [reviewed public site map](../data/targets/public_career_sites.json) adds alternate paths and startup sites. [Source setup](../jobfinder/source_setup.py) creates the per-installation company map. A configured identity block excludes a board before its first network check. Resource guides, screenshots, social posts, funding events and directories retain their research value without creating vacancies.

**Evidence.** [Page indexing](../jobfinder/page_index.py) exposes text and candidate links separately. [Verification](../jobfinder/discover/verified_pages.py) requires supported public destinations and individual role evidence. Job portals need a named hiring organization. An employer with mapped boards can use page verification as a fallback when all its targets have recent zero-job failures or empty results and the identity has no outstanding review flags. The original board receipt stays visible.

**Identity and expiry.** [Posting identity](../jobfinder/discover/base.py) and [storage](../jobfinder/store.py) preserve first-party data when a syndicated copy arrives. The details feed applies the earlier of its observation lifetime and the publisher's deadline. A date-only deadline includes that day in UTC. An exact deadline retains the time and offset. Conflicting IDs and incompatible aliases are withheld. A general application or talent pool does not qualify for the [Fresh openings view](../jobfinder/employer_jobs.py).

## 2. Which worker does what

```mermaid
sequenceDiagram
    participant D as Local dashboard
    participant S as Schedule worker
    participant B as Boards and feeds
    participant W as Page worker
    participant C as Catalog
    D->>S: Start with local app
    loop Check due schedules
        S->>W: Start a due page check under a page lock
        S->>B: Claim a due board scan under a scan reservation
        B->>C: Write verified batches and eligibility outcomes
        B-->>S: Publish target and feed receipts
        W->>W: Publish completed index and verify details
        alt Scan reservation available
            W->>C: Import verified snapshot
        else Another scan holds the reservation
            W-->>S: Record queued snapshot
            S->>W: Retry local import after backoff
            W->>C: Import the current saved snapshot
        end
    end
    D->>C: Read recent openings and employer matches
```

| Path | Trigger and boundary | Evidence and recovery |
|---|---|---|
| Broad discovery | [Collection worker](../jobfinder/collection.py) checks due schedules every 30 seconds. The board interval runs from completion. A partial run with results waits the chosen interval. | [Coverage](../jobfinder/coverage.py) stores target and feed outcomes under `private/coverage.json`. A scoped retry preserves the previous full-run timestamp. A busy broad scan retries in five minutes. |
| Wider web collection | [Page worker](../jobfinder/source_watch.py) follows the enabled boards interval, measured from start. A separate lock prevents overlapping page checks. | The pending file allows recent interrupted work to resume. Complete results replace the last published index. Look at `watch-progress.json`, `watch-report.json` and `verification-report.json` under `private/company-review`. |
| Job detail checks | New links go first. Eligible older links rotate by previous check time. Per-host budgets and publisher cooldowns may span multiple runs. | The [details feed](../jobfinder/discover/page_feed.py) reads an individual verification snapshot. Import retries reuse it. Only a completed import refreshes the employer export. |
| Priority monitoring | P06, P16–P17, P21–P23, P26 and P49 use a separately started [monitor](../jobfinder/monitor.py). | Polling and alert receipts are separate from the full catalog. Preview mode cannot confirm delivery. See [monitor operations](continuous-monitor.md). |
| Scheduled private sources | P09–P13 use individual account configuration and provenance. X recent search remains disabled in V1. | Review the source-specific cursor, required grants and intake evidence. A social lead still requires posting verification. |
| Hosted collection | P50 uses the [hosted runner](../jobfinder/hosted_collection.py). | The owner's local files, private portal cache and local dashboard endpoints remain outside hosted collection. |

Closing a browser tab leaves the local process running. Stopping RoleTrail or suspending the machine interrupts local scheduling. No active process is guaranteed by the Git branch, and an interval does not guarantee every publisher answered during that hour.

## 3. Morning review and application controls

```mermaid
flowchart LR
    J["Fresh openings and saved views"] --> E["Review fit, evidence and requirements"]
    E --> R["Draft résumé and run document checks"]
    R --> Q{"Approved version?"}
    Q -->|Revise| R
    Q -->|Yes| P["Review the specific application"]
    P --> M["Manual handoff or contact autofill"]
    P --> U["Explicitly authorized submission path"]
    M --> X["Confirm actual submission"]
    U --> Y{"Confirmed receipt?"}
    Y -->|Uncertain| Z["Reconcile before any retry"]
    Y -->|Confirmed| L["Application ledger"]
    X --> L
    L --> I["Replies, interview and follow-up"]
    L --> N["Optional Notion mirror or export"]
```

| Workflows | State transition and boundary |
|---|---|
| P01–P03 | Start locally, load preferences, then check any optional account grants. Unknown experience or geography remains visible for review. |
| P18–P20, P45–P47 | Separate role fit from market coverage. Agents can propose evidence and next actions. An applicant selects a role. |
| P24–P25, P48 | Digest and owner-summary delivery require their configured channel and policy. Daily Telegram brief remains a preview. |
| P27–P34, P56 | Draft, verify and approve a résumé version. Autofill and preview leave submission unconfirmed. Email and compatible Lever submission have their own authorization and receipt rules. An ambiguous outcome needs reconciliation. |
| P35–P42, P57 | Preserve the applicant's actual submission record, application stage, private answers and follow-up evidence. Interview practice and outreach are separate actions. |
| P43–P44 | The optional [tracker mirror](../jobfinder/connections.py) and exports use their own configuration. The research database populated through Notion MCP is a dated source snapshot. The hourly collector writes locally and has no implicit MCP credentials. |
| P51–P55, P58–P60 | Automated tests, coverage expansion, future push delivery, independent outage detection, backup and quality review each have separate readiness criteria in the catalog. |

## 4. Data and operational checks

| User question | Evidence to inspect | Interpretation |
|---|---|---|
| Which companies currently have jobs? | `/coverage` and `GET /api/coverage` → `company_matches` | The original groups stay fixed after first publication. Careers labels form a subset. Matched plus unmatched equals the group total. Shared employer labels can match one link. |
| What was advertised today? | `/openings?india=true&posted_days=1` | First restrict to recent observations. Then compare publisher dates against today in India. Undated rows are omitted when the date filter is on. |
| Why can I find a company with no jobs? | `/resources`, `/search`, then `private/employer-openings.csv` | A site may be indexed without posting evidence. Check publisher restrictions, employer identity, empty results, last receipt and deadline separately. |
| Did the last scan work? | `/coverage`, `/collection`, `/monitor` | Inspect the relevant worker. A successful board run cannot establish whether every detail check or delivery succeeded. |
| Did an application go out? | [Application tracker](application-tracker.md) and the individual submission receipt | A result, draft, saved résumé, contact lookup or research row is insufficient evidence of submission. |

### Reproduce the review

Use a disposable checkout with synthetic fixtures. Follow [Contributing](../CONTRIBUTING.md) and the [CI test definition](../.github/workflows/tests.yml) for dependencies. The local activation tests use temporary files and simulated responses.

```powershell
python -m pytest -q tests/test_source_activation.py tests/test_company_match_coverage.py tests/test_employer_jobs.py tests/test_verified_pages.py tests/test_discovery_integrity.py
python -m ruff check
python -m pytest tests/ -q
node --test tools/apply-assist/tests/*.mjs
```

See [review findings](v1-review.md) for the defects exercised and the remaining boundaries.
