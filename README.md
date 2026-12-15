# RoleTrail

[V1 workflow architecture](docs/v1-workflow-architecture.md) · [All 60 workflows](docs/workflow-catalog.md) · [Resource review](docs/resource-review/README.md)

## Local source coverage

Start with [Fresh openings](http://127.0.0.1:8765/openings?scope=companies)
to find individual jobs observed in the last day. Filter by employer, location,
early-career wording or publisher date. To activate the wider page watch on
a fresh local setup, follow [first activation](docs/source-coverage.md#first-activation).

Open [Source health](http://127.0.0.1:8765/coverage) to see when each employer
last returned jobs, filter for India, and review partial, empty or unavailable
boards. Use [Resources](http://127.0.0.1:8765/resources) for the original
employer lists, career pages, import options and research notes.
The [local coverage guide](docs/source-coverage.md) explains the hourly
schedule, how to retry an individual board and how to interpret the counts.

## V1 testing on the rahul branch

[Start on Windows and set up accounts](docs/v1-setup.md) · [Review the pilot results](docs/v1-verification.md) · [Product and GitHub references](docs/v1-references.md)

Open **Search preferences** and save your roles, cities and professional start date. On an empty **Jobs** page choose **Import existing jobs**. Search **All jobs**, save a relevant opening, and approve your PDF in **Résumé Studio**. **Agent team** can find evidence for screening questions and suggest when to follow up. **Applications** keeps your submission record.

Contact autofill is the default. One-time submission is experimental on compatible Lever forms only, with separate approval for each completed form. Employer sign-in, verification challenges and unsupported forms stay manual. X search is disabled in V1. Core search and preparation work without paid credentials.

## Balaji handoff

Check [plan.md](plan.md) for current progress and the next step. Start with the [engineering specification](ENGINEERING.md) and the [organized resource data](resources/README.md). For an offline first run, replay the company and historical opening imports in a separate database. [Browse the 60 workflows](resources/workflows.csv) to find their code and recovery steps. All historical listings need a fresh employer check.

## Running RoleTrail

[Graphite & Cobalt design system](DESIGN.md) · [Applications, approvals and source coverage](docs/graphite-workflows.md) · [Continuous monitoring without Docker](docs/monitor-no-docker.md)

Use Ctrl+K or ⌘K to search the workspace. Open **All jobs** to save a view or **Applications** to switch between table and board. Reviewed email delivery is optional and off by default. No access tokens are required to open the local workspace.

[Continuous job alerts and optional Crawl4AI](docs/continuous-monitor.md) · [Windows and Docker setup](docs/monitor-hosting.md)

For the new continuous worker, use this checkout or the complete monitor ZIP. Open [Priority monitor](http://127.0.0.1:8765/monitor) in your local dashboard to check the last poll and alert status. Run **one** worker per private database. Stop old priority watch schedules before switching.

[Audited pilot setup for Windows, priority alerts, IBM ICA and Vercel](docs/pilot-setup.md)

[![Tests](https://github.com/Rahul21sai/Job-pipeline/actions/workflows/tests.yml/badge.svg)](https://github.com/Rahul21sai/Job-pipeline/actions/workflows/tests.yml)

A private dashboard for finding software engineering and AI jobs, deciding which ones deserve time and tracking what happens after applying. It separates employer openings from research leads and flags unknown experience, location and pay. QA, SDET and testing roles are excluded from recommendations.

[Local setup, credentials and collection roadmap](docs/setup-and-roadmap.md) · [Private Vercel deployment](docs/vercel-hosting.md)

## Open the application

On Windows, extract the project and double-click **Start RoleTrail.cmd**. It runs the local Python server and opens a dedicated browser window. [Windows launcher and first setup](docs/desktop.md)

Open **Sources** to preview links from WhatsApp, LinkedIn, Telegram, Gmail, Instagram or a saved email. Approve selected links for the research inbox. Confirm the employer posting before adding a snapshot to All jobs. **Alerts & sync** shows account setup, local delivery history and a preview of personal digests. [Source capabilities and permissions](docs/source-workspace.md)

Open **Account setup** to configure and check a provider. Use **Schedules** to opt into recurring checks, then choose **Prepare résumé** from a captured job. The résumé studio runs locally, shows which terms your master supports and exports the reviewed version. [Architecture, first-run walkthrough and verification](docs/collection-architecture.md)

Open **Agent team** to delegate a task or run a review cycle across employer boards, social sources, résumé preparation and application review. Select a vacancy for cold email or LinkedIn outreach. The local manager records each specialist’s result and the next action. [Agent team and account setup](docs/agent-team.md)

## Browse jobs

[See the product map and backend architecture](docs/job-catalog.md). After starting the app, open [For you](http://127.0.0.1:8765/jobs) for software, backend, AI and agentic engineering matches, or [All jobs](http://127.0.0.1:8765/jobs?view=all) for the complete locally collected inventory across disciplines. Search, filter, inspect source links and save a role without changing application status. A previous search profile stays in effect until you update it.

Use [Import from Jobs in BLR](http://127.0.0.1:8765/jobs/import) for a saved public results page or copied job detail. Review the preview before importing. A board listing still needs an employer check. Automatic scans are bounded by the configured sources and their upstream filters.

## Review a job and prepare for interviews

Open an opportunity in **All jobs**. Use the previous and next controls to move through the current page. Escape returns to the list with your filters intact.

| Task | Where to go | What to check |
| --- | --- | --- |
| Check a posting | **Overview** → availability | Expand the status for the last successful board observation. An old or failed check needs confirmation on the employer site. |
| Check experience | **Résumé evidence** | Review required and preferred items against line numbers from the latest approved version for this job. Check partial and missing evidence by hand. |
| Ask for a referral | **Referral draft** | Confirm the employer, requisition or posting ID, saved contact and any quoted achievement. Edit and copy the message before leaving the job. The app sends nothing from this panel. |
| Compare employers | Select a company in the table or **Compare companies** in navigation | Compare up to four employers. Check India eligibility, profile matches, available pay, saved funding news and monitor coverage separately. Local monitoring changes require a restart. |
| Save a public job | **Capture job** in the local workspace | [Install or reload the browser extension](tools/apply-assist/README.md), copy the reviewed posting and paste it for preview. Confirm the employer before promoting a research link to a job. |
| Review form values | **Autofill** and the extension | Check the source of each contact value, make corrections, preview again and select the fields to fill. Attach documents yourself. Where supported, [approve one Lever submission](docs/v1-setup.md#submit-one-approved-lever-application). |
| Practise for an interview | **Applications** → a submitted application → **Interview practice** | Work through six questions. A saved description and a verified copy of the submitted PDF can personalize them. Without those records the practice uses the available evidence and role title. Notes clear on refresh. |

These features use your workspace data and deterministic rules. No extra model key, delivery permission or background process is required. For a limited local evaluation of 11 Keka, Zoho Recruit and Workable boards, follow the [India source pilot](docs/source-pilot.md). It accepts reviewed CSV observations and adds no scheduled polling.

## Choose an installation

Install your own clean copy under your own computer account. To help another job seeker, share [the clean source](https://github.com/Rahul21sai/Job-pipeline/tree/balaji) and let them set up their own data. The local instance has a single owner and no login. The [Vercel deployment](docs/vercel-hosting.md) uses Vercel Authentication for that owner's private workspace, remote libSQL storage and private document storage. It is not a multi-user service. Keep personal archives, profiles, credentials, exports and generated résumés private.

The [product map and design review](docs/product-design.md) explain which features run locally, how to check recommendations and what a future shared service would require.

## Start on Windows

Use [the desktop launcher](docs/desktop.md) for the standard setup. The following steps are the PowerShell alternative.

Run these commands from PowerShell on your personal computer with Git and Python installed. If you already have a checkout, back up your private database and use your updated checkout.

```powershell
git clone --branch balaji https://github.com/Balaji91221/Job-pipeline.git
cd Job-pipeline
.\setup.ps1
.\.venv\Scripts\python.exe jf.py serve
```

On Linux or macOS, use Python 3.12 or 3.13.

```sh
git clone --branch balaji https://github.com/Balaji91221/Job-pipeline.git
cd Job-pipeline
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python jf.py serve
```

Open [RoleTrail on this computer](http://127.0.0.1:8765). Stay on loopback. This single-user application has no login. The dashboard, research queue, tracker, résumé comparison and draft tools can be used without an AI subscription.

## Your first session

Start with **[Search preferences](http://127.0.0.1:8765/profile)**. Choose your role titles, skills, locations and optional professional start date. Save the settings, then recheck stored roles offline if you are upgrading or have changed your search. Your saved choices live in the ignored `private/search-profile.json`. Existing `.env` and `jobfinder.yml` files stay intact. A configured `JF_EXPERIENCE_START` takes precedence over the editable date.

1. **Optionally bring in research.** Open Research inbox. Preview a private import pack or add a public hiring link. A company name goes on the watchlist. An imported opening is a dated snapshot for review.
2. **Run a scan.** Select **Scan sources** and check coverage. Review named locations, professional experience and how recently each opening was observed. Use **Job markets** to separate roles open to India from restricted international listings.
3. **Check your evidence.** Open a priority role for the screening explanation. Compare your current and proposed résumé against the same terms. Inspect every new claim. A match percentage only measures term coverage.
4. **Prepare one application.** For model-assisted PDF generation, add your own private LaTeX master, a personal model provider and a working LaTeX installation. Review the rendered PDF. Use **Outreach** to prepare a personal message or LinkedIn profile text. You control every send and application.
5. **Keep the history accurate.** Log a real submission in **Application tracker** with its channel, date and exact résumé. Download Excel as a snapshot. The **Connections** page explains optional external services.

To preview a private ZIP from the command line, run the first command below. The second imports it. Neither command extracts arbitrary files.

```powershell
.\.venv\Scripts\python.exe -m jobfinder.private_pack "$HOME\Downloads\RoleTrail-Intake.zip"
.\.venv\Scripts\python.exe -m jobfinder.private_pack "$HOME\Downloads\RoleTrail-Intake.zip" --commit
```

## Personal setup

Copy `.env.example` to `.env` if the setup script has not already done so. Set `JF_EXPERIENCE_START` only to a confirmed professional start date. Keep your résumé at `master/resume.tex` or set `JF_MASTER_TEX`. Use the profile editor for day-to-day changes. The ignored `jobfinder.yml` remains available for advanced settings. A personal provider receives the chosen résumé and job description when you use model-assisted tailoring.

With the virtual environment active, preview the morning scan and connection payloads. Sending notifications and writing to a remote tracker require separate configuration and explicit actions.

```sh
python -m jobfinder.workbench
python -m jobfinder.connections
```

| Guide | What it covers |
| --- | --- |
| [Architecture and rollout](docs/architecture.md) | Component boundaries, record identity, recruiter rubric, risks and recovery |
| [Research decisions](docs/research-decisions.md) | Which ideas came from videos, repositories and social posts |
| [Discovery](docs/discovery.md) and [market filters](docs/market.md) | Employer boards, remote eligibility, pay evidence and source dates |
| [Morning workflow](docs/workbench.md) and [priority watch](docs/priority-watch.md) | Local schedules, scan health and earlier alerts |
| [Mail, social posts and interviews](docs/inbox.md) | Gmail, calendar, Instagram, Telegram and pasted links |
| [Connections](docs/connections.md) and [owner email](docs/email-digest.md) | Notion, WhatsApp, email and Telegram configuration |
| [Application tracker](docs/application-tracker.md) | Submissions, stages, exact résumé copies and Excel exports |
| [Privacy](docs/privacy.md) and [remote access](docs/remote-access.md) | Data boundaries, credentials and local access |
| [Contributing](CONTRIBUTING.md) | Offline Python tests and browser-assistant checks |

Keep private search packs, personal emails, profile files, API credentials, SQLite data and generated documents out of Git.
