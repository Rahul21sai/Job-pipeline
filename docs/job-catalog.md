# RoleTrail · From a listing to a decision

Open [Jobs](http://127.0.0.1:8765/jobs) once the local server is running. The first question is whether you want to browse the market or review your own matches. Switching views does not delete records or edit your profile.

## Product map

```mermaid
flowchart TD
  A["Employer boards and permitted feeds"] --> B["Record identity, source and dates"]
  C["Saved Jobs in BLR page"] --> D["Preview and approve import"]
  D --> B
  E["Directories and social posts"] --> F["Research inbox"]
  F -->|Opening evidence| B
  B --> G["All jobs"]
  H["Search preferences"] --> I["Check title, location and experience"]
  B --> I
  I -->|Possible match| J["For you"]
  I -->|Outside preferences| G
  J --> K["Read posting and verify gaps"]
  G --> K
  K --> L["Save for later"]
  K --> M["Review résumé and outreach"]
  M --> N["Apply on employer site"]
  N --> O["Log application and follow up"]
  O --> P["Excel snapshot or optional Notion update"]
```

### Choose a view

| View | What belongs here | What to check |
|---|---|---|
| **For you** | The default profile prefers software, backend, ML, AI and agent development. A saved profile can target other titles. QA and testing are excluded from recommendations. | Confirm dates, school or degree alternatives, location and work authorization. A missing requirement may need review. |
| **All jobs** | Captured listings across disciplines, including testing and non-technical roles. Imported and expired records carry labels. | Filters narrow the local inventory. Employers, search terms, geography and upstream pagination bound the scan. |
| **Saved** | Bookmarks kept in the local database. | A bookmark is independent of application status. |
| **Research inbox** | Company names, referrals, directory entries and social posts. | A name or contact alone cannot appear as an opening. |
| **Tracker** | Actual application history, follow-ups and outcomes. | Log the version sent and the submission date separately. |

## System design

```mermaid
flowchart TD
  A["Scan runner"] --> B["Normalize source fields"]
  B --> C[("Catalog metadata")]
  B --> D[("Job evidence and decisions")]
  E["Import preview"] -->|Confirmed board cards| C
  E -->|Private ZIP| F[("Research and snapshots")]
  C --> G["Catalog API"]
  D --> G
  F --> G
  H["Local profile"] --> I["Eligibility rules"]
  I --> G
  I --> J["Personal brief and alerts"]
  G --> K["Search, facets and job detail"]
  K --> L[("Bookmarks")]
  K --> M["Résumé workbench"]
  M --> N["Applicant review"]
  N --> O[("Application history")]
  O --> P["Exports and follow-ups"]
```

The diagrams show logical boundaries inside one FastAPI application and SQLite database. A source scan records catalog metadata and the corresponding job rows in a single transaction. Personal assessment happens separately. A broader record can exist without a workbench job ID. Opening an external link, creating a draft or bookmarking does not log a submission. The browser receives a page of filtered cards, and the detail endpoint returns longer evidence on demand.

| Decision | Implementation | Failure to guard against |
|---|---|---|
| Separate the catalog from a recommendation | [Capture](../jobfinder/store.py), [personal rules](../jobfinder/eligibility.py) and [catalog API](../jobfinder/catalog.py) | Filtering the whole market by one person's interests or notifying them about previously approved QA jobs |
| Keep evidence attributable | [Board import](../jobfinder/blr_import.py) and [research imports](../jobfinder/private_pack.py) | Mistaking an intermediary link, relative date or company lead for a verified vacancy |
| Support repeated review | [Catalog browser](../jobfinder/ui/catalog.js) and [browser regression](../tests/test_catalog_ui.py) | A late response replaces a newer search, bookmarked jobs disappear or Back loses filters |
| Protect private work | [Web boundary](../jobfinder/web.py) and [workspace checks](../tests/test_web_workspace.py) | Showing another person's file or using their provider account |

### Add Jobs in BLR listings

1. Open [All jobs in Bangalore](https://jobsinblr.in/jobs/) or [Software Engineer · 1–3 years](https://jobsinblr.in/software-engineer-jobs/?exp=1-3). Save a public results page as HTML in your browser.
2. Go to [Import from Jobs in BLR](http://127.0.0.1:8765/jobs/import). Upload the HTML file only. Leave the detail address blank for a results page. For one job, use the full job detail URL and paste the visible page text or attach its saved HTML.
3. Review the preview and confirm the import. A preview expires after 15 minutes. The form accepts up to 2 MiB in total and 100 distinct postings per batch.
4. Open **All jobs**, search by company and confirm the source link. A result page may contain only its current page of cards. Relative dates are left unset. If the page is incomplete or the board changes its markup, use one detail page at a time.

The importer reads the supplied text locally. It never executes saved scripts, fetches the file's assets, requests browser cookies or submits to a third party. A listing's board ID protects repeat imports. A matching company, title and location triggers a review flag. Both listings stay visible until stronger evidence identifies a single vacancy.

The catalog groups independently observed employer board records when the employer, native requisition and role agree. For a YC private import, a specific Ashby application URL must match a directly observed Ashby posting, including the tenant, posting ID, employer and role. An older import can supply missing link evidence without overwriting newer observations. Conflicting IDs or destinations keep separate cards and a reason for review. On job detail, each source retains its own dates and link. Saved links continue to resolve through either catalog ID.

Identity is evaluated from the local database before filtering and pagination. A failed source scan supplies no new evidence. A bookmark, a prepared résumé and a confirmed application remain independent. Native employer requisition IDs and source sightings are retained on new scans. Earlier rows can acquire them on a subsequent successful observation.

### What the review established

- The public Jobs in BLR page combines family and experience controls. An individual listing can contain two links to the same posting and an intermediary destination. RoleTrail uses separate view and category controls, exposes the destination host and leaves the final application to the applicant.
- A bounded REA browser scenario on an isolated local preview exercised **All jobs → Backend → For you**. The browser tests also check search, detail navigation, URL restoration, literal text handling, saved state and mobile width. No personal browser or third-party scripts are bundled with RoleTrail.
- The catalog caches repeat computations in memory. Cold queries still inspect local rows, so a large, hosted catalogue would need indexed database projections, stable pagination and an asynchronous refresh process. See [shared service design](product-design.md#hosted-service-design--proposed) before considering internet exposure.

Run one installation per owner under a private computer account. There is no shared login service. Never publish a working database, contact directory, private ZIP, generated résumé or personal connection configuration. The separate scheduled ChatGPT search cannot directly update an offline local database.
