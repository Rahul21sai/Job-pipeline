# RoleTrail V1 source coverage

The dashboard counts employer records with a matching individual posting observed in the last 24 hours. A board can be healthy and return zero openings. A listing observed today can have an older publication date. One board can serve several reviewed employer names, and an employer can have several boards. Counts for boards, career URLs, company records and individual jobs are separate measures.

## Discovery and matching

1. The local company register supplies names and candidate URLs. A directory match is a research lead. Check the employer identity, public hiring URL, sample titles and posting destinations before activating a board.
2. The local board sweep reads the reviewed registries in `data/targets`. An employer key includes the platform and tenant. The registry preserves the case expected by each vendor and suppresses duplicate tenants. Regional Oracle sites use an approved region and site number. Workday supports explicit country searches in addition to the profile cities. India results must match their location. A separate global search can cover employers that use internal location codes.
3. Employer pages that list Darwinbox roles can supply titles and individual posting URLs directly. Only the reviewed company pages are requested. Repeated titles with distinct tenant and posting IDs remain separate. When a later page fails, the earlier results remain available with partial status.
4. The independent public page watcher includes `public_career_sites.json` alongside local sources. The watcher honors access restrictions and retry windows. Its index, Crawl4AI results and link candidates are separate from the verified job catalog. Details require employer evidence, an individual role and an application path or job schema. When present, issuer dates, expiry and locations are read from JobPosting markup.
5. `tools.reconcile_sources` maps reviewed names and explicit aliases to board IDs. A parent company search can remain separate from a division when there is no reliable division identifier. The matching engine also checks exact company names and current page receipts.
6. Fresh openings excludes closed, expired, historical, inaccessible-link and out-of-window results. The local preview shows a labeled sample during a slow rebuild, checks freshness again, and refreshes automatically. It never contributes to ingestion, alerts or reporting.

## Checking alternate sources

Compare the zero-count rows from the last full snapshot with the supplied careers URLs, directory evidence, recent page captures and Crawl4AI links. Keep the original names and URLs for the comparison. A login wall, disallowed URL, unrelated tenant or redirect to another brand needs its own review. Skip rate-limited hosts until their retry window ends.

* Register a reviewed alternate in `data/targets/regional_boards.json` with its employer, source identifier and evidence URLs. Verify the board through the hourly adapter and inspect individual job links. A listing page can be limited to a region, category or first page.
* The static adapters read public job tables, cards, hosted boards and employer RSS feeds. They use an employer-specific layout, title and direct posting URL. An older publication date stays visible. Location filters use evidence from the posting, even on an India search page.
* Shared Workday tenants can represent different employers. The reviewed Booking Holdings site has a separate key from Priceline in collection, manual imports and detail lookup. Unreviewed sites on this tenant stay out.
* Jio publishes an engineering category with a first page of dated listings. Preserve the employer's encoded link values and require separate requisition IDs. Never use the advertised category total as a posting count.
* A SmartRecruiters result can be partial. Each check verifies up to 12 new details, carries verified current IDs forward and retries remaining details on later sweeps. Global fallback is limited to explicitly enabled boards with a successful empty India response.
* Run a targeted collection when the scheduled board scan is idle. Refresh the register with `python -m tools.reconcile_sources`. Confirm that each new source has a receipt in Source health. Compare the full set of canonical posting URLs for each employer against the paginated Fresh openings API. Count distinct jobs separately from alternate employer labels.

## Operating the local pilot

Run the dashboard, collector and monitor through `tools/local_session.py`. Source health and Schedules show the last completed receipts and the next due time. The configured interval is a target. Network delays and long sweeps can delay the next start, and workbench reservations prevent simultaneous imports. An employer refresh does not reset the time of the last complete sweep.

Use `python -m jobfinder.coverage --target provider:tenant` for a targeted refresh of an approved board. Run `python -m tools.reconcile_sources` after registry changes. Run `python -m jobfinder.source_watch --missing` when adding approved pages and `python -m jobfinder.source_watch --verify` to recheck details while the watcher is idle. The hourly worker also runs these stages. A queued import is retried when the workbench is free.

Keep company-level CSVs, raw captures, local credentials, third-party input lists and database files under the local private workspace. No application submission or outbound notification is part of a coverage check.

### Checking the dashboard after a refresh

Compare each queued URL with the complete Fresh openings index, including the employer boards. One vacancy may appear under a native board even when a verified page also supplied it. Compare canonical URLs first. An alternative URL is equivalent only when the platform, employer tenant and posting ID agree. Do not count the startup preview or add counts from overlapping filters.

If a registered employer or portal page times out, a previously verified detail can remain visible until its original deadline or 24-hour cutoff. The verification report records the number retained. A changed detail result, an expired deadline or an unapproved source prevents reuse. A successful empty listing page supplies no evidence for retention.

### Optional Firecrawl review

Keep the reviewed plan at `private/firecrawl-review/eligibility.jsonl`, one record per employer. An eligible row needs `company`, its approved `seed`, the public career page `url`, and `eligible` set to true. Lower numeric `priority` values run first. Keep held rows in the file with their reasons. The tool rechecks eligibility against the local inventory and cooldowns.

Run `python -m tools.firecrawl_review` to inspect local captures. This path requires no key. For a separately authorized paid review, store `FIRECRAWL_API_KEY=` followed by the key in the ignored file `private/firecrawl.env`. Run `python -m tools.firecrawl_review --firecrawl --limit 10` for up to ten page requests. The run checks available credits, observes publisher access policies and records requested URLs before sending them. An interrupted request stays marked to avoid duplicate charges. Compare the private JSONL results with the provider dashboard before manually retrying a failed request.

The hourly collector never spends Firecrawl credits. Both review modes produce candidate links. Confirm employer identity, individual vacancy links and the adapter response before adding a board to the hourly registry.

## Recurring coverage checks

[Fresh openings](http://127.0.0.1:8765/openings?scope=companies) shows job cards linked to the supplied company records. [Source Health](http://127.0.0.1:8765/coverage) shows the last measured coverage, recent gains, losses and leading reasons for gaps. Each label counts once even if several boards serve it. A single posting may match more than one supplied label, for example a company and its India record. Unique job totals count it once.

For a morning review, start with [India and early-career titles](http://127.0.0.1:8765/openings?scope=companies&india=true&early=true). Set the role, location or posting window and click **Save filters**. An unfiltered visit to Fresh openings restores those filters in that browser. A shared URL overrides them. Clear filters to forget the saved search. The title heuristic can miss relevant roles. A recent sighting means a collector saw the listing within 24 hours. Check the employer's date, details and eligibility before applying.

### What runs

```mermaid
flowchart TD
  S[Hourly local schedule] --> B[Employer boards and job feeds]
  S --> W[Public pages and access policies]
  W --> C[Approved captures and optional Crawl4AI extraction]
  C --> V[Verify individual job details]
  B --> M[Ingest and deduplicate]
  V --> M
  M --> D[Fresh openings and company filters]
  D --> H[Compare coverage after completed scans]
  H --> U[Source Health and private company report]
  H --> Q[Prioritize gaps and regressions]
  C --> Q
  W --> Q
  Q --> E{Independent source check}
  E -->|Exact tenant and active posting IDs| B
  E -->|Same employer with direct job links| W
  E -->|Empty or temporary error| R[Retry when due]
  R --> Q
  E -->|Restricted or ambiguous| A[Hold for review]
```

1. The collector runs its board and page schedules independently. Page verification can queue an import while a board scan holds the writer lock. The pending import reuses its verified snapshot.
2. Every minute a separate local thread looks for a newly completed scan with at least one successful source. It records the latest settled snapshot once per scan ID. Several completions between polls are measured together. The private report uses the same visibility and expiry checks as the dashboard. It retains up to 336 summary points. A loss can come from an expiry, a delisting, a failed check or a changed feed.
3. At most once per hour the reviewer inspects fresh public receipts, including Crawl4AI results tied to the same capture. It rotates additional HTML inspection in groups of 96. Only links with one unambiguous owner enter the queue. Previously registered boards, manual destinations and restricted, stale or ambiguous evidence are excluded.
4. A single worker claims up to 16 candidates per hour with a 15-minute lease. It rotates among employers, preferring direct evidence and coverage gaps when attempt times tie. Empty checks can return after a day. Temporary failures back off and move to review after four attempts. Restricted sources remain held. No paid scraping service, login, applications or notifications are invoked by this reviewer.
5. A public board must have an exact normalized employer name and tenant, an allowed adapter, no block decision, and live postings whose IDs and URLs agree. A new same-employer career page must pass address and robots checks and return a titled job link. Redirects and domains shared by multiple company records are held for review. Each accepted source enters the next applicable scheduled scan. Only successfully ingested, visible job postings affect coverage.

### Local operations

The existing collector, enabled board schedule and `private/company-review/enabled` are required. The local opt-in file is `private/company-review/improve-enabled`. Removing that file pauses new discovery and measurements. Existing registered sources remain scheduled. The optional Crawl4AI runtime uses its own `crawl-enabled` marker. Hosted and alternate database sessions cannot start the reviewer.

Use `python -m jobfinder.source_improvement` from the local environment to run one due check. It shares the worker lock and the hourly limit. A running worker, disabled schedule or missing opt-in causes no requests. No web server request launches this review.

| Local file under `private/` | What to inspect |
| --- | --- |
| `coverage-outcomes/latest.csv` | One row per company with job counts, change, gap, recent checks and links |
| `coverage-outcomes/latest.json` and `trend.json` | Most recent summary and rolling history |
| `company-review/improvement-status.json` | Measured scan ID, most recent review, candidate count, results and next eligible time |
| `company-review/source-candidates.json` | Per-link evidence, decision, attempts and retry time |
| `company-review/improved-sites.json` and `improved-boards.json` | Local additions after verification |
| `company-review/verification-report.json` | Verified, queued or imported page details |
| `company-review/crawl-status.json` | Extraction or browser progress and failures |

If totals change, compare the company report to the previous scan, then check the board or page receipt. A page with no direct job links and an employer reporting zero jobs are different outcomes. A held source needs independent evidence of ownership or permitted public access. The workflow keeps ambiguous matches out of the dashboard and never guarantees an opening at every employer.

## Alternate employer sources

1. Start with the company register and its previous 24-hour results. Keep the supplied label and URL together. The number of labels can exceed the number of distinct employers because names change and the supplied sheets overlap.
2. Review the employer's published careers links, board directory and recent page receipts. Run the local Crawl4AI worker on eligible captures. Preserve access limits, cooldowns and ambiguous ownership as separate outcomes. A page read, a role-like link or a careers homepage alone does not qualify as an opening.
3. Store confirmed board profiles and public evidence in `data/targets/regional_boards.json`. Jobvite tenants share a host, so the collector checks the exact employer, tenant path and slug. Trakstar and Freshteam use an explicit employer allowlist. The Indium adapter checks the public detail for up to two recent records because that feed omits its publication flag. Individually reviewed Fibe and Aegis details cannot discover new URLs by themselves.
4. When Himalayas is enabled, the general India search and company checks share one request budget. A company result must match its profile, employer name, posting URL, location and expiry. Both searches use the same job identifier. A capped or interrupted employer scan preserves the rows already validated and reports a partial result.
5. The hourly board runner fetches these sources, updates the local catalog and publishes source health. The page monitor runs separately. After adding sources, run a targeted scan and `python -m tools.reconcile_sources` in the local environment. Use the exact name and original website for any reviewed alias. Keep the hiring employer on the job card.
6. Compare the current catalog against the company filters on `/openings` across every results page. Check the India filter separately. Report unique job links, newly matched records, source failures and partial results independently. “Seen in the last 24 hours” describes when the collector encountered a job. Use the posting date and employer application page to check its age and availability.

### What the hourly check verifies

| Source | How RoleTrail decides what to show |
| --- | --- |
| Kula, GrowthX and Jobvite | Check the exact public tenant and the visible application card. GrowthX uses reviewed role routes. Review new routes before adding them. |
| Qure.ai, NetWeb Software and Jar | Parse public listings, excluding unpublished and hidden roles. The Aditya Birla Capital and QBurst entries monitor individual URLs and need separate discovery for replacement openings. |
| Phenom | Match the public search result to its individual detail by tenant, job ID, sequence and title. Closed, held, expired and conflicting results are discarded. BCG requires Technology and Engineering on both pages. Check at most 12 details per source, rotating through search offsets. |
| Globant | Discover detail URLs from the official XML sitemap. Recheck the two most recent IDs and rotate six other links each hour. The job record and visible article must agree. |
| Himalayas | General search keeps the India filter. Only reviewed company profiles marked `include_global` may contribute international jobs. Reuse a matching discovery response once within an hour. A rate limit pauses remaining network requests across the process. |

The collector writes the department supplied by Lever to the catalog. The company index uses it for the Meesho Tech and Paytm Product filters. Other team views use a reviewed employer, posting URL, supplied domain and role-specific title. A company record may share openings with another label. The employer and direct URL remain on the original card.

The dashboard counts distinct listing URLs seen within 24 hours. Large boards can take more than a day to rotate through. A partial result means the collector verified some listings and could not verify the entire source in one pass. A listing that ages out of the window can reappear on a later check.

### Employer, team and regional coverage

The company counter measures supplied records with at least one qualifying job. A search for a team can show a subset of the parent's cards. A single listing keeps one URL in the feed. A second regional or product label can increase company coverage without adding another job.

| Source | Collection and limits |
| --- | --- |
| Wipro, Fujitsu and Godrej | Check a bounded rotation of individual pages. Wipro and Fujitsu use a public sitemap and verify the localized requisition, employer, application control and dates. A sitemap entry alone cannot become a job. |
| Colgate-Palmolive | Read the published job feed, check the employer and expiry, and remove general talent pools. |
| Freshteam, Kula and Zoho | Check the reviewed employer tenant. Freshteam dates can be enriched from an optional local detail receipt matching the same role for up to 30 days. |
| TestMu AI | Recheck specific employer IDs with matching structured data and an active application control. New IDs require discovery. |
| Google Careers | Search the first public results page per product. Require a matching product in both the role title and job slug, plus a matching employer and location on the card. A keyword in the description alone does not qualify. |
| Wise Platform | Search the public Wise board, verify the tenant and exact team phrase, and bound detail requests. An older Wise role can also have a distinct URL on the corporate site. |
| Block, Deliveroo and Keywords Studios | Use explicit business-unit fields or verified employer statements. A role in another division cannot qualify through the parent company's name. |
| Atlassian and Ocado Group | Read the public Atlassian jobs table and select team labels from the title. Ocado Technology needs a first-party statement of affiliation in the job description. A software job family alone is insufficient. |
| Qapitol, Aufait, Hike and Crest Data | Validate the official role URLs. Hike requires a matching application control. Crest Data rechecks two known detail pages. Qapitol verifies the employer, role ID and job detail. |
| IDFC FIRST Bank and QUEST Global | Require matching Phenom job identifiers and employer-specific detail checks. |
| Inshorts and Indus Net Technologies | Use the approved Zoho and Freshteam career pages and reject unrelated tenants. |

The live collector reads the reviewed registry. Run `python -m tools.reconcile_sources` after an import, check the job counts by source, then verify the corresponding filters under `/openings`. Keep directory leads, restricted pages, empty searches and failed checks separate in the review report.

## Verifying company and team coverage

The hourly schedule retains the employer and URL supplied by the board. An opening can match more than one workbook label. Use the unique URLs in the openings index to count listings, and use the label count to measure how much of the supplied inventory has matches.

| Source | What the hourly check verifies |
| --- | --- |
| CGI and MTOAG | Read the public listing page. Require a separate posting URL, the correct employer and visible role information. CGI also requires the tenant and matching position ID. Keep a malformed MTOAG location blank. |
| EPAM, TeamGantt and OpenXcell | Recheck a bounded set of known details. EPAM requires a matching schema ID, dates, location and visible Apply control. TeamGantt and OpenXcell require both current index membership and application evidence. New posting identifiers require further discovery. |
| Gnani.ai, CoinSwitch and ByteDance | Check the employer brand and individual job identifiers. Shared group or sister-brand listings cannot be assigned to an employer by association alone. |
| HomeLane and NTT DATA Services | Use the employer's public board and the first India results page of the Services board, respectively. |
| Wayfair and Traveloka | Rotate through employer-published detail links. A partial result preserves verified cards when the per-run limit is reached. |
| Red Hat, Salesforce and Broadcom | Add product searches to each existing tenant. Match a workbook product only when the reviewed job title and URL agree. Preserve each job's original location. |
| MuleSoft, GMI Cloud, WiseTech Global and SAIC | Use approved Workday, Ashby, SmartRecruiters and Oracle tenants. Distinguish MuleSoft from Salesforce's general board. SAIC (USA) requires a US location on the public requisition. |
| McKinsey technology, Intuit Mailchimp and IndiaMART | Recheck five individual public details. Require the active McKinsey technology record and its application ID, the Mailchimp team in the job description and the matching Intuit application, or the role's own IndiaMART application links. New IDs need separate discovery. IndiaMART gives no location on these pages. |
| KPIT and Vahan | Preserve each KPIT TalentOjo URL fragment because it carries the requisition identifier. Only the public first page is checked. For Vahan, match each public job card to its own application form, up to twelve per check. |
| Altoros, Baremetrics, Darwinbox and Oxagile | Check the employer name on Workable even with zero listings. An empty response with the right identity is a monitored board and contributes no job. |

Verify each newly matched employer through `/api/openings?employer=...`, following offsets until the reported count is reached. Compare canonical URLs with the current catalog. Confirm the latest completed sweep in Source Health and read the schedule from `/api/collection`. Record timeouts, empty results, partial results and restricted pages separately. Last seen and date posted are different fields.
