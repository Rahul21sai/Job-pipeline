# RoleTrail design review

**Goal** — Help a job seeker decide what to do next with evidence they can verify. Measure success by how often reviewed jobs lead to meaningful replies and interviews. Keep the applicant’s information and choices private.

## Product map

```mermaid
mindmap
  root((Daily shortlist))
    My search
      Roles and skills
      Locations and experience
    Opportunities
      Employer postings
      Leads and referrals
    Decisions
      Requirements and source dates
      Apply, verify or skip
    Preparation
      Evidence and résumé comparison
      Applicant approval
    Follow-through
      Submissions and follow-ups
      Interview and outcome
    Reliability
      Source health
      Workspace boundaries
```

## What a first-time user does

1. Choose **Search preferences**. Enter role phrases, locations and skills. Confirm qualifying experience or leave the date blank. The default search is for early-career engineering and AI jobs. Company boards, title rules and geographic eligibility still reflect that audience.
2. Run a scan. Start with the employer link and its explicit requirements. A failed source needs attention even if another board returned fifty roles. A manually imported opening stays in its own section until it can be checked.
3. Select one posting. Review the actual requirements and available evidence. A higher keyword count cannot resolve years of experience, an unverified qualification or a location restriction.
4. Compare a draft with the original résumé. Inspect the final PDF, send any personal message yourself and apply directly. Log the submission separately.
5. On the next visit, check follow-ups first. When changing roles or locations, recheck stored postings offline. Refresh the feed to learn about new or closed roles.

## Which inputs control a decision?

| Input | Authority | Typical mistake to avoid |
| --- | --- | --- |
| Person and history | Private résumé, explicit profile edits, real tracker events | Treating a skill on a wish list as résumé proof |
| Location | Explicit hiring country and allowed work arrangements on the vacancy | Assuming all remote roles permit work from India |
| Experience | Mandatory years, their units, valid alternatives and confirmed employment dates | Treating office days as years or assuming a degree has been confirmed |
| Identity | Employer board and requisition, otherwise a normalized direct link plus role context | Collapsing two openings on a careers page or replacing employer terms with aggregator text |
| Time | Employer publication, first local observation, latest check and submission time are separate | Giving an older job a new date when the applicant saves a draft |
| State | Applicant-confirmed action or provider acknowledgement | Counting a résumé as sent or resending after an ambiguous response |

A few practical boundaries matter. The scorer can work without a model subscription. A model can suggest wording for a selected draft and classify certain unclear descriptions when enabled. It does not have authority to mark an application sent, pick a recipient or change a calendar. A new claim needs a person to verify it even if all automated checks pass.

## What happens when a source changes?

```mermaid
flowchart TD
    A[Source response] --> B{Valid payload?}
    B -->|No| C[Record source failure and retain prior data]
    B -->|Yes| D{Same requisition?}
    D -->|No| E[Save new observation]
    D -->|Yes| F[Resolve strongest source and changed fields]
    E --> G{Enough current evidence?}
    F --> G
    G -->|No| H[Show verification step]
    G -->|Yes| I[Evaluate against profile]
    I --> J[Display match or reason to skip]
    H --> K[Check employer description]
    K --> G
```

A positive response with no results differs from a malformed response. A role absent from a partial scan is not proof of closure. Recheck saved evidence when a board changes a description, URL or source timestamp. A recheck has no authority to refresh observation dates. If an old release assumed a degree alternative was met, use the offline recheck before relying on old decisions.

## Review findings and repeatable checks

| Risk found during review | What changed | Where to verify |
| --- | --- | --- |
| Setup assumed the original applicant’s preferences | Separate profile editor, offline recheck, explicit locations and preservation of legacy configuration | [Onboarding tests](../tests/test_onboarding.py) |
| Imported records looked like scan results | Independent sections and counts, scan feedback, next actions, mobile browser scenarios | [Dashboard tests](../tests/test_home_dashboard.py) |
| A weaker syndicated copy could change a stronger employer decision | Reassess the stored source and reject outdated detail results | [Source tests](../tests/test_discover_details.py) |
| Durations, unrelated skill minima or unconfirmed degree alternatives could distort the decision | Require relevant units and check qualification evidence | [Eligibility tests](../tests/test_eligibility.py) |
| An untrusted browser origin or a neighboring workspace could access data | Local bind, host and origin validation, scoped PDF paths and separate-process checks | [Workspace tests](../tests/test_web_workspace.py) |
| Drafts could replace each other and generated markup could alter a link or add a command | Distinct attempts, structure checks and constrained compiler flags | [Guard tests](../tests/test_guards.py) and [pipeline tests](../tests/test_pipeline_stub.py) |
| A second installation could replace a Windows task or send from the wrong database | Account and checkout scoped tasks, legacy-task checks and live CLI database validation | [Scheduler tests](../tests/test_scheduled_tasks.py) and [delivery tests](../tests/test_connections.py) |

Compiler restrictions reduce risk. They do not create a filesystem sandbox. Use a trusted résumé template on a personal machine. A hosted renderer should accept only structured text edits, escape text at the template boundary, reject new markup and run an isolated, disposable worker with denied network access and no credentials.

## How to share RoleTrail today

Share the source branch or a clean release archive. Each person should install it under their own operating system account, choose their own profile, and use their own private storage and provider accounts. Do not share a working checkout, local profile, private import pack, inbox files, database, Notion page, generated PDFs, browser session or secret file.

There is **one owner per running application**. Separate folders avoid accidental overlap. They cannot stop another user with filesystem access from reading those folders. Use operating system permissions and separate user accounts. The dashboard has no account login. Its loopback and host checks cannot protect an exposed server or replace user authentication.

## Hosted service design · proposed

Build the first shared release around an authenticated API and one relational database. Retain the same screening functions. Add an asynchronous worker for slow operations. Defer separate services until volume or operational isolation requires them.

```mermaid
flowchart TD
    A[Signed-in applicant] --> B[API and workspace membership check]
    B --> C[Private profiles and applications]
    B --> D[Read-only public job catalogue]
    E[Scheduled employer checks] --> D
    D --> F[Evaluation worker]
    C --> F
    F --> G[Private decisions and follow-ups]
    G --> B
    B --> H[User-approved operation]
    H --> I[Durable delivery queue]
    I --> J[Provider receipt or reconciliation]
    H --> K[Isolated résumé renderer]
    K --> L[Private versioned files]
```

| Boundary | Proposed contract | Release test |
| --- | --- | --- |
| Identity | Derive workspace from authenticated membership on every request. Use database row policies and workspace-scoped keys. | Two users request each other’s IDs across lists, details, events, exports, jobs and files. Return no foreign content or metadata. |
| Public job data | A source, tenant and requisition identify a public vacancy. Private referrals, messages and their associations stay private. | Two users can follow one public vacancy while maintaining unrelated notes, scores and histories. |
| Files and credentials | Use workspace-scoped private storage, short-lived access links and separate encrypted provider grants. | Revocation invalidates future access and delivery. Never expose credentials to a model, compiler or log. |
| Background work | Carry workspace identity and an operation ID through the queue. Recheck access on execution. Record a durable intent with the state change. | Replay a job after a worker crash and after a revoked connection. Suppress duplicates. Reconcile uncertain sends before retry. |
| Privacy lifecycle | Offer export, disconnect and deletion. Expire private drafts and backups under documented retention rules. | Restore a test backup, check isolation again, then prove deletion covers files, queued tasks and provider grants. |
| Operations | Measure source success, time since successful scan, stale evidence, duplicate rate, manual corrections and interview conversion by source. | Inject throttling, invalid JSON and provider timeouts. Surface degraded coverage without inventing a successful day. |

### Release sequence

1. **Individual use now.** Run the local version from a clean checkout. Verify a genuine search and a fully reviewed application before configuring any automatic delivery.
2. **Private pilot.** Give several applicants independent installations. Ask each to find one credible role, explain why it appeared, remove an unsuitable result and export their history. Record confusion and false positives without collecting raw résumés.
3. **Hosted beta after isolation tests.** Build the proposed identity, storage and worker boundaries. Require successful restore, account revocation and cross-account access tests before adding real personal data. Keep external delivery opt-in.

[System architecture](architecture.md) · [Research decisions](research-decisions.md) · [Privacy](privacy.md) · [Access and deployment](remote-access.md)
