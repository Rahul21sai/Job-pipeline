# How RoleTrail collects a job and prepares an application

The [continuous worker](continuous-monitor.md) handles rapid employer checks in a separate process. It shares the local catalog with the general scans described here. See its [runtime and alert queue](architecture.md#continuous-monitoring-and-application-preparation).

RoleTrail is a single-owner application. FastAPI serves the browser, Python runs the same domain functions from scheduled tasks and commands, and SQLite holds the candidate's working history. A browser tab can close during collection. The server or the optional Windows task must be running for another check to start.

## Runtime and ownership

```mermaid
flowchart TD
  UI["Browser on this computer"] --> Settings["Account setup and consent"]
  Settings --> Vault["Per-user credential store"]
  UI --> Schedule["Schedules and receipts"]
  Schedule --> Worker["Worker or Windows task"]
  Worker --> Board["Employer adapters"]
  Worker --> Inbox["Authorized source adapters"]
  Vault --> Inbox
  Board --> Observations["Posting observations"]
  Inbox --> Leads["Research inbox"]
  Manual["Saved pages and public links"] --> Leads
  Leads --> Review["Owner checks employer posting"]
  Review --> Observations
  Observations --> Catalog["Vacancy identity and catalog"]
  Catalog --> Studio["Versioned résumé studio"]
  Catalog --> Tracker["Application ledger"]
  Studio --> Applicant["Owner reviews and applies"]
  Applicant --> Tracker
  Tracker --> Mirror["Excel export or opted-in Notion sync"]
```

In plain text, an authorized source produces either an employer posting or a research lead. The candidate confirms a lead before it becomes a catalog entry. Both the general catalog and the personal shortlist use the same identity rules. The studio saves evidence against a vacancy. The tracker records what the applicant actually did.

| Boundary | Durable state | Evidence available to the owner |
| --- | --- | --- |
| Account setup | A credential store scoped to the OS account and checkout. Windows uses current-user DPAPI. POSIX uses owner-only directory and file permissions. | Saved configuration and the most recent read-only check for that configuration. A delivery receipt is separate. |
| Collection | Per-source schedule, interval, due time, cursor and run history in the application database. A separate per-source lock serializes pollers. | The schedule page shows local times, observed count, added count and incomplete runs. A paused schedule stays paused across restarts. |
| Identity | Raw employer observations, imported evidence, source IDs and destinations. The catalog computes a canonical view while retaining historical IDs. | Job detail lists the source observations. Conflicting records carry an identity review reason. |
| Recommendations | Local profile, role preferences and location evidence. | **All jobs** exposes the captured catalog. **For you** ranks SDE, backend, applied AI and agentic AI for the Bengaluru preset. Remote eligibility depends on the countries the employer actually names. |
| Résumé review | Immutable version inputs, employer snapshot, master text, selected draft and approval timestamp in private SQLite. | Before/after keyword counts use one denominator. The candidate can inspect the line supporting each matched term, excluded terms and PDF layout. |
| Application | Ledger IDs, submission dates, channels and optional uploaded copies of the résumé actually sent. | Reviewing, downloading or opening a tracker record leaves the submission date empty. The applicant explicitly records the sent date and channel. |

## One opening appearing three times

Suppose a founder posts a role on X, YC links to it and Ashby lists it for the employer. You can paste the public X post and the employer link in Sources for review. If a Gmail alert and a Telegram forward also contain the same URL, the inbox keeps one research entry, lists the channels that supplied it, and records first and last capture per channel. Repeated polls preserve the owner’s review decision. At this point the post alone has added zero vacancies. A confirmed employer posting can enter the catalog immediately.

For the YC copy to join the Ashby opening, the import needs the specific application destination. The publisher ID, board tenant and posting path must agree with the captured evidence. For example, an AiPrise snapshot containing only the YC listing has insufficient evidence. An enriched YC snapshot naming the matching Ashby posting can resolve the pair. A matching role title and city alone leave separate records for review. Independently observed employer postings can also share a native requisition, subject to disagreement checks. Different native requisitions stay distinct. A bookmark or résumé version saved before reconciliation can still use its old catalog key. Details and test cases live in the [catalog implementation](../jobfinder/vacancy_identity.py) and [identity regressions](../tests/test_vacancy_identity.py).

Tracking uses its own stable IDs. Where a Notion page already holds another verified URL for the same opening, the mirror can return a reconciliation reason and leave the owner's page, stage and original applied date intact. It also protects a foreign ledger ID and competing candidate pages. The Excel export renders a snapshot of the local ledger. See the [offline mirror cases](../tests/test_identity_sync.py).

## Source coverage

| Source or destination | What the pilot can do | Account or owner action |
| --- | --- | --- |
| Configured employer boards including Workday, Greenhouse, Lever and Ashby | Run the existing sweep on a schedule. Keep source coverage and job observations. | Enable Employer boards. The configured watchlist determines coverage. |
| Gmail | Read a named custom label, extract supported links and advance through bounded pages. | Complete the desktop read-only OAuth flow or supply an existing credential. Gmail grants mailbox read scope. The label limits RoleTrail's requests. |
| Telegram | Read the owner’s forwarded links from a dedicated bot. A separate bot can deliver an owner digest. | Configure the intake bot and owner identity. Set up alert delivery separately. |
| Instagram | Look up a configured hashtag and collect supported posts. | Use an authorized account with the required endpoint access. High-volume queries can exceed the window. |
| X | Paste a public post link in Sources. | Automated search is planned for V2. V1 ignores restored schedules. |
| WhatsApp | Paste public links from a chat. Configure and check a Business sender for optional owner digests. | Select which inbound link to share. An actual outbound send uses the separate delivery workflow. |
| LinkedIn and Indeed | Import a posting link or supported links in a saved alert email. | The user selects the link or alert. |
| Jobs in BLR | Preview and confirm a saved page or job detail. | The imported date records an observation. Verify availability before applying. |

## Failure and recovery

- **Two workers wake up together.** Both read due work. One obtains the source lock and rechecks the database before issuing the request. An employer scan also reserves the shared sweep to coordinate with a manual scan.
- **A process exits mid-poll.** The OS releases the lock. The next worker records the interruption. Intake commits recognized links and cursor progress together. Cursors are scoped to the effective source account. Switching Telegram bots resets the offset before polling the new bot. An in-flight response whose account changed is discarded. A repeated batch retains owner review decisions. The employer sweep uses its existing replayable writes.
- **A provider is unavailable.** The ledger records a partial or failed run and applies bounded backoff. A missing search result during an incomplete run provides no closure evidence. The operator can inspect account verification and attempt history separately.
- **Two editors change a résumé.** Saving uses a parent version and a request fingerprint. Replaying an identical request returns the saved version. A conflicting edit requires the newer version to be reloaded. Only the reviewed version unlocks its downloads.
- **Storage and privacy.** Keep the application database, exports, résumés, environment files and OS account private. Private résumé text is stored in SQLite. Use an encrypted user volume and back up the local database while all writers are stopped. Credentials have their own storage and recovery path. Redacted receipts show timing, counts and status.

## Walk through the pilot

1. Start a clean installation with **Start RoleTrail.cmd**. Open **Schedules**. Each source starts paused. **Account setup** shows the credential fields and the scope of each verification.
2. For a fictional, key-free pass, run the cross-workflow regression below. The test temporarily enables the dormant X adapter. It uses a temporary store, a fictional token and an in-process provider fixture. Two runs produce two research links, one confirmed opening and one reviewed PDF. The test records a submission only at the final explicit tracker step.
3. For your first actual shortlist, configure search preferences, enable **Employer boards** and inspect the first run receipt. Open **For you** and review a posting. **All jobs** includes roles outside the personal focus. A fresh installation has an empty history until the first import or collection completes.
4. From the details page select **Prepare résumé**, enter the job description and master, review the draft and approve a specific version. Download its PDF or UTF-8 text. Return to the application tracker after submitting at the employer. If you want a copy of exactly what you sent, upload that file when logging the submission.

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_collection_to_application.py -q
.\.venv\Scripts\python.exe -m jobfinder.collection --status
```

For scopes, read-only verification and credential recovery, see [account setup](connector-setup.md). For run timing, input limits, recovery and installing the optional scheduled task, see [collection operations](collection.md). For artifact approval and PDF limits, see [résumé preparation](resume-workspace.md).

## If multiple people need a hosted service

**Today:** each installation serves one OS user. For a hosted version, the first design change is an ownership key on every setting, posting observation, bookmark, secret grant, draft, download and application. Enforce it at the storage and API boundaries and test cross-user isolation before accepting real candidate data.

Use a transactional database and a durable queue with per-tenant source leases, attempt IDs and an outbox for delivery receipts. Move account credentials to a managed secret store, add per-tenant encryption, quotas and retention, and give every approval a user identity. Apply separate scopes to collection, sending, calendar writes and tracker changes. Make grant revocation cancel queued work. Export and delete a user's data across the queue, database, backups and object storage with an explicit retention policy. These are future deployment requirements.
