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

## From a public page to an hourly board

A page read, a browser render and an extracted link are separate from a job. The public source review can use Crawl4AI and sanitized browser captures for investigation. Reverse API Engineer is optional and runs outside the dashboard environment. The review used its local session and HAR utilities with a deterministic analysis backend. The scheduled collector needs no agent, browser session, Firecrawl key or hosted model for these adapters.

The workflow for a newly verified source is as follows.

1. Match the original employer record to its public site. Keep subsidiary, product and referral listings separate. Skip access restrictions, expired events and closed roles. Verify the employer, exact URL and listing fields before registering a source.
2. Add the approved URL and evidence to `data/targets/regional_boards.json`. The `static` registry routes reviewed hosts to the adapters in `jobfinder/discover/`. Each adapter checks its exact company, slug and URL, respects the employer's public access rules and reads the current listing data every run.
3. Preserve employer detail URLs whenever they exist. A role on a shared page requires a specific title and application evidence. For these postings, **View on careers page** uses a visible title text fragment or section anchor. If a browser ignores the text fragment, find the displayed title on that page. A general application form never becomes a job URL. The collector does not submit forms.
4. Run `.venv\Scripts\python.exe -m tools.reconcile_sources`. When collection is idle, run a targeted import such as `.venv\Scripts\python.exe -m jobfinder.coverage --target static:bluepi --target static:zerodha`. Reconcile again after the receipt. A selected import preserves the full-sweep schedule.
5. Compare the receipt in Source health against the actual employer filter in Fresh openings, including subsequent pages. The counts can differ after deduplication, expiry and source checks. One employer can have several boards, and a reviewed team assignment can be searchable under an additional company without creating another posting.

### Maintenance

- The DMart adapter follows the public search tiles. EY GDS follows a bounded number of next-page links and preserves confirmed openings when the result set is partial.
- Zerodha's public listings response is read through the same host and robots checks as the browser worker. Partner roles are excluded.
- Rentomojo uses specific reviewed PyjamaHR postings. Review additional URLs as they become available. Expired details drop out.
- An employer can leave an old role on an undated page. Confirm availability on the employer site before applying. An hourly check updates **last seen**, never the publication date.
