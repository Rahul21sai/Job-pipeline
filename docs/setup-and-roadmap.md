# Set up RoleTrail and complete your first job workflow

RoleTrail runs on your computer. Start with search preferences, one employer opening and a reviewed résumé. Public employer discovery, saved jobs, the application tracker and the local résumé studio do not require an AI subscription. Live discovery needs internet access; saved records remain available offline.

## Install or update

Use Python 3.12 or 3.13 and a personal, writable folder. For an existing installation, stop the server and scheduled writers before backing up `data/`, `private/`, `.env`, `jobfinder.yml`, your master résumé and generated documents. Keep those copies private. Preserve any custom résumé or output paths as well. Account credentials saved through the UI live separately; see [account storage and migration](connector-setup.md).

For a new Windows installation, clone the repository or download and extract the source, then double-click **Start RoleTrail.cmd**. The launcher asks before installing missing dependencies. The PowerShell alternative is:

```powershell
git clone --branch main https://github.com/Rahul21sai/Job-pipeline.git
cd Job-pipeline
.\setup.ps1
.\.venv\Scripts\python.exe jf.py serve
```

On Linux or macOS:

```sh
git clone --branch main https://github.com/Rahul21sai/Job-pipeline.git
cd Job-pipeline
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python jf.py serve
```

For an existing Git checkout, use `git status` to check local changes, then `git pull --ff-only origin main` from its `main` branch. Resolve local changes before updating; do not discard your files to force an upgrade. On Windows, reopen the launcher and accept a dependency update if requested. On Linux or macOS, activate the existing virtual environment and run `python -m pip install -r requirements.txt` before restarting.

Open [RoleTrail](http://127.0.0.1:8765) on that same computer. The application is a single-owner local workspace without a login. Keep it bound to loopback. [Windows troubleshooting and offline installation](desktop.md) · [Remote-access boundaries](remote-access.md)

## Follow one opening through the dashboard

1. **Preferences:** choose SDE, backend, applied AI or other target titles, locations and skills. Enter a professional start date only when confirmed. Saving preferences does not rescore older rows automatically; use **Recheck saved jobs** when your search changes. Default recommendations exclude QA/SDET titles.
2. **Sources:** preview a public hiring link or import a saved Jobs in BLR page. Review the source and employer destination. Social posts and email links first enter **Research inbox**; a saved company name is not an active vacancy.
3. **For you / All jobs:** search and filter the captured inventory. Open the detail, inspect country and experience requirements, and save the role. Saving is independent of application status.
4. **Prepare résumé:** use the selected job in **Résumé studio**, paste a factual master, prepare a draft, review its evidence and approve a version before downloading. This studio selects from your master text and exports locally with ReportLab; it needs neither a model key nor LaTeX. The older model-assisted workbench has separate provider and LaTeX requirements. [Résumé studio guide](resume-workspace.md)
5. **Agent team / Application autofill:** carry the selected vacancy into its next step. The browser assistant supports specific Greenhouse, Lever and Ashby posting routes. Preview and approve the fields to fill, then review screening answers and attachments on the employer site. [Agent team](agent-team.md) · [Form handoff](workflow-agent.md)
6. **Applications:** record a submission after it actually happens, including the date, channel and résumé version. An opened employer link, saved job, prepared packet or downloaded PDF does not count as a submission. [Tracker and exports](application-tracker.md)

The home review queue and job browser use the [Stitch design project](https://stitch.google.com/projects/4873387389217454201) as their layout reference. The implemented screens use stored application data. The design canvas contains illustrative metrics and additional screen concepts; it is not a live job feed or a complete list of implemented features.

## Add only the accounts you need

Open **Account setup** for supported intake and delivery accounts. Save one account and use its read-only check before enabling a schedule. A successful account check does not mean a message has been delivered. [Provider setup and credential storage](connector-setup.md)

| Capability | Required setup | Where to continue |
| --- | --- | --- |
| Public employer discovery, imports, saved jobs and tracker | No provider key; internet for live employer checks | [Discovery](discovery.md), **Sources**, **For you** |
| Local résumé studio and PDF export | Your factual master text and installed application dependencies | [Résumé studio](resume-workspace.md) |
| Optional model-assisted tailoring | A personal model-provider key in local `.env`, private LaTeX master and working LaTeX engine | [Workbench](workbench.md), `.env.example` |
| Gmail or supported social intake | The relevant account grant/token and the requested label, query, hashtag or private bot scope | [Account setup](connector-setup.md), [Schedules](collection.md) |
| Owner alerts or tracker mirror | Your chosen Telegram, SMTP, WhatsApp or Notion settings; explicit delivery/sync configuration | [Alerts and sync](connections.md), [Email digest](email-digest.md) |

Copy `.env.example` to `.env` only if `.env` does not already exist. Keep actual keys out of chat, commits, examples and command arguments. The template names the supported variables. UI-saved account settings take precedence over that connector's environment settings. See the linked account guide before moving a checkout or configuring a scheduler under a different OS account.

## Collect new jobs and understand alert timing

**Schedules** controls recurring collection while the local server runs. A source's enabled state, last check, next check and recent receipts are visible there. The host must remain awake. The optional Windows collector task can run due checks while the dashboard server is closed. Private sources require their own configured accounts. [Collection setup](collection.md)

For a small priority watch, first inspect the registered boards:

```sh
python -m jobfinder.watch --list
python -m jobfinder.watch --board greenhouse:databricks --board ashby:notion
```

The example creates a quiet local baseline and exits; later invocations report changes. It installs no schedule. Select up to five boards from the registry, confirm that their current employer feeds work, and keep the same watch database. Start with two or three useful boards before expanding. Delivery requires the separately configured Telegram destination and an explicit `--send` invocation. [Priority-watch setup, polling limits and delivery recovery](priority-watch.md)

The watcher detects title matches; it does not run the full applicant eligibility gate. It can surface a US-restricted or otherwise unsuitable role. Read the market label and employer requirements before acting. A remote label alone does not establish permission to work from India. The broad scan and catalog expose more eligibility evidence, but missing country, experience or sponsorship information still needs review. Keep employer publication dates separate from first observation times. No polling setup guarantees that you see a listing before every other candidate.

## Local and hosted application

| Surface | What runs there | Data and limits |
| --- | --- | --- |
| Local RoleTrail | Dashboard, SQLite history, configured collection, résumé workflow, agents and reviewed handoffs | Your own installation and account settings; keep the server on loopback |
| [Private Vercel application](vercel-hosting.md) | The same dashboard, remote database, live bounded employer scans, saved jobs, Résumé Studio, tracker and reviewed workflow | Requires provisioned libSQL, protected deployments and private storage; initial hosted scans cover three named official boards |
| [Static Vercel example](../examples/vercel-preview/README.md) | Browser-side search, market/source filters and listing detail | Five explicitly fictional examples; no live collector, database, account login or application submission |

Deploy the repository root with `app.py` for the operational private application, following [the hosting guide](vercel-hosting.md). The static example is excluded from that deployment. Existing local data is not uploaded automatically. A shared service for multiple job seekers still needs separate authenticated accounts and per-user isolation.

## Priorities for the next release

| Priority | Next improvement | Completion evidence |
| --- | --- | --- |
| 1 | Reliable small-board alert pilot | Healthy source receipts, known publication/detection times, explicit geography review and one verified owner delivery |
| 2 | Clearer location preferences | Independent office-city and remote-country choices; fixtures for Bengaluru, other Indian offices, India remote, worldwide, US-only and unknown-country roles |
| 3 | A smoother first application | One recorded walkthrough from imported role through evidence review, approved résumé, supported form handoff and an explicit submission record; save/restart preserves state |
| 4 | Broader useful coverage | Add verified boards and sources based on relevant openings and failure rates; keep duplicates, expired roles and unsupported source claims visible |
| 5 | Shared hosted application | Authenticated, isolated accounts and tested background jobs, storage, backup/restore and deletion before handling real users' private data |

These are delivery priorities, not claims that the remaining capabilities are already running. See [architecture](architecture.md), [product decisions](product-design.md) and [contribution checks](../CONTRIBUTING.md) for the implementation and test boundaries.
