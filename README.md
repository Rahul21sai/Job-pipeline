# Job Pipeline

[![Tests](https://github.com/Rahul21sai/Job-pipeline/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/Rahul21sai/Job-pipeline/actions/workflows/tests.yml)

A personal job-search dashboard for software development and applied AI roles. Find openings on configured employer boards, check location and experience, prepare a résumé for a specific posting and keep track of applications and replies. The database lives on your computer.

## Start on Windows

From PowerShell on your personal computer, with Python and Git installed, run the following commands.

```powershell
git clone https://github.com/Rahul21sai/Job-pipeline.git
cd Job-pipeline
.\setup.ps1
.\.venv\Scripts\python.exe jf.py serve
```

Open [the local dashboard](http://127.0.0.1:8765). A clean installation has no personal applications, saved openings or résumé. Research and tracking work without a model key.

## Get to a useful shortlist

1. Open **Research inbox**. Save a hiring post, browse the startup and investor directories or import your private company watchlist. Posts from X, LinkedIn, Instagram and Substack are starting points for checking the employer.
2. Run `.\.venv\Scripts\python.exe -m jobfinder.workbench` to scan configured sources and preview the daily digest. Open **Job markets** to review results. Check the original employer posting before applying.
3. Separate India-based and eligible remote roles from postings that require residence elsewhere. For years-of-experience checks, set `JF_EXPERIENCE_START` to the actual qualifying employment start date. Check any role-specific requirements yourself. A salary or prestige ranking in a screenshot does not establish eligibility.
4. For a selected role, provide an approved private LaTeX master through `JF_MASTER_TEX`, a personal model provider and a working LaTeX installation. Review the proposed résumé and the checks before uploading it to the employer.
5. Record a submission in **Application tracker** after you send it. Keep the exact PDF, employer link, date, status and next follow-up with the application.

If you have a private import pack, preview it first and then write the records locally. Adjust the filename to match your download.

```powershell
.\.venv\Scripts\python.exe -m jobfinder.private_pack "$HOME\Downloads\Job_Finder_Private_Pack.zip"
.\.venv\Scripts\python.exe -m jobfinder.private_pack "$HOME\Downloads\Job_Finder_Private_Pack.zip" --commit
```

A company in the research watchlist gains automatic monitoring when a working board for it is configured. The app keeps employer publication dates separate from its own first observation and preserves distinct openings on a shared careers page. Historical listings can close.

## Automation and privacy

The [morning workflow](docs/workbench.md) can run on a personal machine with the scheduler enabled. [Priority watch](docs/priority-watch.md) checks selected boards more often. [Email delivery](docs/email-digest.md) needs owner SMTP settings, and Telegram alerts need separate credentials. The app does not send recruiter messages or submit applications automatically. Do not expose the local dashboard publicly without authentication.

Keep candidate facts, contact lists, personal configuration, mail, databases, PDFs and exports out of Git. The details and external provider boundaries are in the [privacy guide](docs/privacy.md).

## Documentation

| Topic | Guide |
| --- | --- |
| System plan and daily decisions | [Job-search plan](docs/job-search-plan.md) |
| Installation and first scan | [Workbench](docs/workbench.md) |
| Remote eligibility and salary evidence | [Market filters](docs/market.md) |
| Application history and exports | [Application tracker](docs/application-tracker.md) |
| Importing native job alerts | [Email import](docs/email-import.md) |
| Using your dashboard from another device | [Remote access](docs/remote-access.md) |
| Development and offline testing | [Contributing](CONTRIBUTING.md) |

Run the Python tests with `python -m pytest tests/ -q` in the project environment. The browser assistant tests use `node --test tools/apply-assist/tests/*.mjs`. Continuous integration runs on Windows and Linux.
