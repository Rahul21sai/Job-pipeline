# Job hunt workbench

A private, single-user workflow for SDE I, SDE II and applied AI roles. The company watchlist, sources checked today, newly observed postings and submitted applications have separate counts. Every candidate-facing handoff keeps the employer link and the evidence behind the decision.

## First run on Windows

Use a personal computer and personal accounts. Keep the checkout out of shared or employer-managed folders. Back up your existing data directory before switching versions. No database replacement is required.

1. Run the project setup from the repository root. Choose the checkout containing the RoleTrail overview.
2. Start the dashboard. Open the printed local address, normally `http://127.0.0.1:8765`.
3. Open **Search preferences** from the overview. Enter your target titles, work locations, optional skills and optional confirmed professional start date. Add `Remote` and the countries where you can work if you want remote roles. Save before scanning.
4. In **Research inbox**, preview the private ZIP and check its counts before importing. Alternatively, import a private company CSV. If you have a shortlist CSV with company, title, official_url and source_seen_at, import that as a second batch. Confirm the employer link before preparing an application. Original screenshots, directory contacts and résumé PDFs stay out of Git.
5. Use **Job markets** for saved openings, **Make a resume** for a chosen job description, and **Application tracker** to log a real submission and the actual PDF. Tailoring needs a working personal provider and LaTeX engine. Discovery and tracking work without a model key.

```powershell
.\setup.ps1
.\.venv\Scripts\python.exe jf.py serve
```

Preferences apply to future scans from the dashboard, command line and scheduled workflow. RoleTrail saves the editor's settings in `private/search-profile.json`, which Git ignores. Saved titles and locations replace the starter search lists. Skills supplement the skills read from the private master résumé. Existing `jobfinder.yml` settings for the résumé, author and other advanced options remain available. A `JF_EXPERIENCE_START` value in `.env` takes precedence over the date in Search preferences. With neither date set, an opening with a stated positive experience minimum goes to manual review. Roles with no minimum can still pass the experience check.

Select **Recheck saved jobs** after saving preferences to refresh existing scores and verdicts offline. The equivalent command is `.\.venv\Scripts\python.exe jf.py regate`.

### Turn on the private morning workflow

Fill the owner mailbox and SMTP fields in your local `.env` following the [email guide](email-digest.md). A morning run collects postings and assesses them with deterministic checks. It retries the funding feeds when due, and previews an email with new results, due follow-ups and funding headlines. The optional `--classify` flag enables model calls for unclear experience requirements. A personal Claude provider can also be used separately for the selected résumé. Use a currently available model on your own account.

```powershell
.\.venv\Scripts\python.exe -m jobfinder.workbench
.\.venv\Scripts\python.exe -m jobfinder.workbench --send
.\tools\install-workbench.ps1 -At 08:30 -WhatIf
.\tools\install-workbench.ps1 -At 08:30
```

Use the second command once to test your delivery. The scheduler can take over on subsequent days. The example is 08:30 in the computer's timezone. Set the Windows clock to India time for 08:30 IST. The task runs while signed in and catches up after a missed start. Scheduled startup time and actual message time differ by the scan duration. Choose one broad daily scan if the Telegram job already runs from this checkout.

The Windows installers give each account and checkout its own task name. Before migrating an older `JobFinder-PrivateMorning` or `JobFinder-DailyBrief` task, open Task Scheduler and verify the account in **General** and the checkout path in **Actions**. Disable the matching old task and wait for any current run to finish. Then run the installer from the intended checkout and use the name it prints to check the new schedule. Follow the same steps when moving a checkout. Remove the scoped morning schedule by running `.\tools\install-workbench.ps1 -Remove` from that checkout.

On a persistent Linux machine using UTC cron, the equivalent is below.

```cron
0 3 * * * cd /absolute/path/to/Job-pipeline && .venv/bin/python -m jobfinder.workbench --send >> /absolute/private/path/job-finder.log 2>&1
```

A partial sweep can send useful matches with a coverage warning and returns a nonzero exit for the operator. If all sources fail, the runner holds delivery and preserves prior records. Each run records its last scan, coverage counts, mail outcome and funding outcome in the local SQLite table `workbench_runs`. See [daily email delivery](email-digest.md) for uncertain SMTP receipts. Never use SMTP retry loops that guess whether a message was accepted.

### Get earlier alerts

Start with two to five important official boards. [Priority watch](priority-watch.md) explains how to set a quiet baseline, configure a separate schedule and enable a private Telegram notification. The quick watch and broad scan serve different purposes. Confirmation of residence, experience and sponsorship remains part of opening each job. At a regular fifteen-minute cadence, a newly visible posting can wait close to fifteen minutes before detection even when everything is healthy. Board publication delays, outages, closed postings and notification delivery add time. No global coverage or first-applicant guarantee is possible.

## Architecture and operating choices

| Stage | Component | Responsibility |
| --- | --- | --- |
| Research | Local CSV import, saved social links, two publisher feeds, [native alert import](email-import.md) | Keep research candidates, provenance and employer postings separate. No contact-database upload. |
| Discovery | Official company boards, ATS adapters, selected licensed or configured sources | Store employer and observation dates separately where available. Scope high-frequency checks to a short allowlist. |
| Fit and market | Eligibility gate and [market filters](market.md) | Identify role level, required experience and geography. Separate US-restricted remote, other-country remote, and India/worldwide. Compare only declared annual base pay within currency. |
| Tailoring | Selected master, keyword extraction, proposed résumé, deterministic checks, LaTeX/PDF | Verify claims, page structure and searchable text. Only supported keywords that appear visibly in the résumé may enter PDF metadata. Missing evidence becomes a gap. |
| Applying | Employer link, local [contact-field assistant](../tools/apply-assist/README.md) | Use the [workflow agent](workflow-agent.md) to prepare one vacancy. Preview its eligible blank fields and choose which to fill on the employer form. The applicant reviews screening and consent, attaches the exact PDF and submits. |
| Relationships | Research inbox → Outreach, local app ledger | Prepare an HR email, connection note, founder message or follow-up. Send through your chosen account or the optional single-recipient SMTP flow. Record native sends and set follow-ups. [Team guide](agent-team.md) |
| Tracking | SQLite, [tracker and Excel exports](application-tracker.md) | Separate drafts, actual sends, replies and interviews. Keep job IDs, posting links, audited stage changes, dates and available PDF snapshots. |
| Operations | Morning runner, optional owner SMTP and Telegram | Preview without delivery. Persist receipts and source health separately. One unavailable board must not turn into a claim of no openings. |

### Using research sources

Open **Discovery sources** in Research inbox to browse startup job boards, investor directories and public social channels. Start with Y Combinator’s Bengaluru filter for local roles or its wider jobs board for more locations. Use investor directories to find companies and follow their own career links. Use **Save a lead** to paste a useful public post, newsletter article or board listing. A saved link stays in the research queue while you verify the specific opening on the employer’s careers page or official applicant tracking system. Check the role’s experience and location requirements there before applying. The dashboard displays the manual catalog offline, and `GET /api/research/sources` returns the same catalog as JSON.

Use startup maps, employer directories and agency portals to discover companies. Entrackr and Inc42 feeds supply dated funding headlines; a funding event is a reason to research a team. Check the round with the company, find the founder/CTO through the company's own pages or normal LinkedIn search, and write during the same week if there is a genuine reason. The two feeds can miss deals or publish articles after the close. The app tracks reviewed source links and does not infer that a deal is a vacancy.

Save useful Instagram, LinkedIn, GitHub and X links via Research inbox. Use LinkedIn and Naukri native alerts. Import an exported alert locally or check one [Gmail label](inbox.md) on demand. Apollo People Search and agencies are optional company-specific research channels. This version has no live Apollo connector. Use [Connections](connections.md) for opt-in, one-way Notion updates. Excel and CSV exports are independent snapshots. Automatic LinkedIn scraping, connection bots, bulk contact enrichment and employer submissions are not enabled. [LinkedIn's automation guidance](https://www.linkedin.com/help/linkedin/answer/a1341543), the [Greenhouse job-board API](https://developers.greenhouse.io/job-board.html), [Lever's postings API](https://github.com/lever/postings-api) and [Ashby's public postings API](https://developers.ashbyhq.com/docs/public-job-posting-api) document the relevant interfaces.

## How to measure progress

Prioritize explicit India eligibility, relevant experience and a defendable piece of work. Keep worldwide or US-based remote separate when local hiring permission is unclear. Set a personal INR/USD salary floor only when you know your target. A social salary list alone never qualifies a job.

After one week, inspect healthy sources, time from first observation to application, and missing publication dates. After enough real applications, compare screens or interviews per submission by channel and role. Review the recorded résumé when one channel consistently produces responses. For the next batch of screenshots, preserve original filenames and hashes, deduplicate employers and keep unreadable claims marked unknown.

## Next deployments

1. Enable the schedule on the chosen personal always-on host; verify an owner email and a private alert receipt.
2. Expand the small evidence-backed company categories and the verified-board register in order of qualified openings. Historical broad-scan rows can persist after closure; verify each employer page before acting. The priority watcher reconciles its own successful snapshots.
3. Add account-backed connectors only when the desired access, consent, terms and field scope are clear. Add authentication before exposing the local service to any network. Keep credentials, mail, personal contact details, databases, CVs and exports private.
