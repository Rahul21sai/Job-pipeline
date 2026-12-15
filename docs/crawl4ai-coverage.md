# Hourly careers-page coverage

The owner's local V1 dashboard can run Crawl4AI alongside the employer board adapters. The [small monitor connector](crawl-pages.md) is separate and has its own configuration. The hourly worker uses the existing company register, saved public pages and approved employer URLs. There is no hosted crawler account or model key.

## Enable on Windows

Run from an existing V1 checkout with the local company inventory installed. Keep the optional dependencies separate from the dashboard.

```powershell
uv venv --python .venv/Scripts/python.exe private/crawl-runtime
uv pip install --python private/crawl-runtime/Scripts/python.exe -r requirements-crawler.txt
```

The renderer can use locally installed Chrome. If a Chromium executable is needed, install the Playwright headless shell with `private\crawl-runtime\Scripts\python.exe -m playwright install chromium --only-shell`.

For a new setup, run `.venv\Scripts\python.exe -m jobfinder.source_watch --enable`, enable Employer boards in Schedules, set the interval to 60 minutes and let the first public page scan finish. On an existing setup with captures, run the following once.

```powershell
.venv\Scripts\python.exe -m jobfinder.source_watch --crawl4ai
```

This creates `private/company-review/crawl-enabled`, processes the current captures and verifies individual openings. Keep the local dashboard running for scheduled checks. Removing the marker between runs disables this additional worker. The hosted application and other user databases do not start it.

## How listings reach the dashboard

1. The page watch checks approved public URLs. It respects access restrictions, isolates transport failures and retains individual results. Use `private/company-review/crawl-sites.json` for reviewed alternates keyed by existing company name, with each value an array of URLs.
2. The pilot comes from `private/career-page-review-2026-12-16.csv`. Rows with a **Review step** starting with **Compare** use **Company** and **Supplied URL**. Crawl4AI runs CSS extraction locally on eligible captures, including the remaining register. Ambiguous ownership and inaccessible pages stay in the review report.
3. When the CSS pass misses a pilot employer, a separate Playwright browser tries one eligible page for that employer. It starts from the saved HTML, restricts network requests and passes the resulting DOM to Crawl4AI. Pages that rely on third-party scripts, sign-in or unsupported requests can remain unresolved.
4. The verifier matches the source and employer, checks individual job details and deduplicates links. Only accepted listings reach the local job catalog. Native source evidence takes precedence over duplicate crawler discoveries.
5. [Fresh openings](http://127.0.0.1:8765/openings) shows jobs seen in the last 24 hours. [Pilot companies](http://127.0.0.1:8765/openings?scope=pilot) includes jobs from all connected sources for those employers. Search for **Crawl4AI** to isolate jobs attributed to that worker. A recent observation does not establish a posting date.
6. Board collection runs on its own schedule. A temporary employer connection failure gets one retry. Database writes retry transient lock conflicts in bounded batches. A partial run with saved jobs stays marked partial while normal hourly scheduling resumes.

## Check a run

Use Source health to compare the page scan, crawler, detail verification, board and feed receipts. If a board scan holds the catalog lock, verification can wait for import. Do not launch overlapping manual scans.

- `private/company-review/crawl-status.json` records attempted renders, successful extractions and candidate links. These counts do not establish open jobs.
- `private/company-review/verification-report.json` records accepted jobs and import status.
- `.venv\Scripts\python.exe -m tools.crawler_inventory` rebuilds `private/crawler-inventory.csv` and the remaining eligible page list. Employers held for crawling may have an active board.
- `.venv\Scripts\python.exe -m tools.retry_career_pages` rechecks eligible transport failures. Access restrictions still apply.

Keep the register, page snapshots, browser runtime, reports and local database outside Git.
