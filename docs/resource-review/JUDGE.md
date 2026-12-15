# RoleTrail V1 independent source review

**15 December 2026 · Decision for the pilot**

Use RoleTrail’s own job records for search, the public employer page for applications and the private Notion catalogue for source tracking. Prioritize fresh individual postings with an employer, a role title, a working destination and a recent observation. Keep the observation date separate from the publication date. A company directory, a post about hiring or a page that returned HTTP 200 is insufficient evidence of a vacancy.

## What the checks established

- **The 472 previously unresolved employers.** All 472 received a disposition. There were 306 alternate URL checks across 172 names. The remaining names relied on existing evidence, access limits and manual review. Eleven newly discovered boards returned jobs in adapter tests. A twelfth name matched Amazon’s existing board. The 33 additional readable careers pages overlap two board matches. That gives 43 newly matched labels and 429 unresolved at this stage. A readable page can still contain zero vacancies. [Alternate careers evidence](alternate-careers.md)
- **The 511 previously indexed employers.** The initial CSV shows 473 with no direct links, 26 with verified openings, six unconfirmed, five access-limited and one identity hold. The first 406 unique detail URLs came from 23 distinct named employers. The label and employer counts differ because of aliases. A further search for the 473 found 145 candidate hiring pages. Each needs its own posting checks. [Verification method](verified-openings.md)
- **The first ingestion and its retry.** The first targeted pass reported 476 unique jobs and 447 additions. It included 406 verified page jobs but both new portal calls failed. The subsequent three-feed retry reported 26 ClanX cards, 728 EarlyApply rows and 449 verified details, with 660 additions across those feeds. The 449 include the original 406, plus 43 detail pages from Jobspresso, Remote.co and Remotive. Do not sum these observations as new jobs. Publisher counts change between requests. Check current receipts in [Source health](http://127.0.0.1:8765/coverage).
- **Quality gates.** Check the two reviewed mappings for Abbott India and Amazon India after normalizing trailing slashes. Keep failed or partial Workday checks visible. Re-run detail verification after website indexing, then ingest with the normal job store and verify the timestamp. Searchable text and unverified leads must remain out of the verified job count.

The audit compared private scan logs, per-company CSVs, the normalized job export, the [portal implementation](../../jobfinder/discover/additional_portals.py), the [page reader](../../jobfinder/discover/page_feed.py) and the agent reports. The figures above are dated checkpoints. This review did not access the live job database or perform additional ingestion.

## Decisions on all 16 unique links

The supplied list contains 17 mentions including Rozgar. Hiring Right Now appears twice. Tracking parameters are omitted below. **Public** means an independent first-party search found publisher evidence. **Team** means a browser or connector review supplied the direct observation and the independent search did not confirm all details. **Mixed** marks evidence from both.

| Resource | Evidence | Decision and effect in V1 |
|---|---|---|
| [ClanX](https://jobs.clanx.ai/) | Public | **Collect.** Use individual role links and stable slugs. Preserve work mode and location separately. The indexed page and live scan showed different totals, so use the last successful receipt. [Connector notes](portals/clanx.md) |
| [EarlyApply](https://earlyapply.site/) | Team | **Collect with limits.** Use the linked public snapshot, require recent observation and India evidence, validate job destinations and keep employer data on conflicts. The 24-hour limit concerns last sighting. It cannot establish the original posting date. [Connector notes](portals/earlyapply.md) |
| [Dropbox on The Anti Job Board](https://www.theantijobboard.com/startups/companies/dropbox) | Public | **Use Dropbox’s board.** Confirm on [Dropbox Careers](https://www.dropbox.jobs/) and reuse its Greenhouse connector. A second company profile does not merit another copy of the same jobs. [Evidence](portals/anti-job-board-dropbox.md) |
| [Speedrun short link](https://t.co/hcKBwSHvsI) | Mixed | **Review next.** The redirect opens [talent enrollment](https://speedrun-talent-network.com/join/). The separate [public job search](https://speedrun-talent-network.com/jobs) exposes role, workplace and date filters. Check reuse permission and direct employer destinations independently. No enrollment is needed to research the board. |
| [Arsh Goyal’s list](https://x.com/arsh_goyal/status/2132515438156517533) | Team | **Resolve employer names.** Twenty handles are leads. Start with the Bengaluru candidates Sarvam, Smallest, Composio, Dodo Payments, Emergent and Aina. Confirm identity and official job links before counting vacancies. |
| [AnyAPI YC W27](https://getanyapi.com/yc-w27) | Public | **Research employers.** The directory lists 66 startup candidates and hiring signals. Verify public company identities and careers links. Avoid importing founder contacts or implying confirmed batch membership. [Evidence](portals/anyapi-yc-w27.md) |
| [Rozgar](https://www.rozgarjobs.in/) | Public | **Manual discovery.** Its [terms](https://www.rozgarjobs.in/terms) prohibit scraping and republication. Borrow the idea of a recent-entry-level filter, backed by RoleTrail’s own verified dates. [Evidence](portals/rozgar.md) |
| [The Anti Job Board](https://www.theantijobboard.com/) | Public | **Manual discovery.** Respect the [no-scraping terms](https://www.theantijobboard.com/terms). Group roles by employer and location using original data. Keep outreach under user control. [Evidence](portals/anti-job-board.md) |
| [Inroad](https://inroad.work/) | Team | **Research only.** The [RSS feed](https://inroad.work/rss.xml) contained guidance rather than role details. Do not automate the restricted app. Show source freshness. [Evidence](portals/inroad.md) |
| [Hiring Right Now](https://hiringrightnow.com/) | Team | **Hold.** An off-domain policy redirect does not prove equivalent ownership, an authorized feed or current vacancies. Preserve one reference. [Evidence](portals/hiring-right-now.md) |
| [Canwe workflow](https://canwe-guides.vercel.app/hired/) | Public | **Use the workflow idea.** Show a daily shortlist ranked from fresh observations. Explain fit, retain the source link and require a deliberate application decision. No additional vacancy feed. |
| [Aloha post](https://x.com/alohaproxy/status/2132392146128781614) | Team | **Résumé QA reference.** Check text extraction, plain headings and consistent dates. The final image needed sign-in. Do not implement unverified callback multipliers, keyword quotas or universal ATS rules. |
| [Crack Cold Email](https://crackcoldemail.vercel.app/) | Public | **Writing reference.** Ground an optional draft in a specific role and a verifiable project. No conversion promise or automatic sending. |
| [Monid short link](https://t.co/LUDulWda8B) | Mixed | **People research only.** The [destination](https://monid.ai/lp/free-people-api) concerns profile and contact enrichment. It does not establish open positions. No sign-up, lookup or contact import. |
| [Outbound skills](https://outboundskills31.lovable.app/?w) | Team | **Hold.** The landing page asks for an originating post link. The underlying skills were not inspected. Do not install or execute unknown packages. |
| [GoGetJob](https://gogetjob.fit/) | Team | **Manual outreach only.** The landing flow requires résumé input. Keep private files local. There is no verified standalone job feed. [Evidence](portals/gogetjob.md) |

The existing [Codebasics Instagram reel](https://www.instagram.com/reel/DgsOMSaNudZ/) was also checked by the team. Its visible caption supports attaching concrete project evidence to a short introduction. The caption is not a job listing. Workbook and screenshot references should retain their original source identifiers, and dated event mentions need a current, public hiring link before promotion.

## Release checks

1. Open [job search](http://127.0.0.1:8765/search?kind=jobs) and check exact postings, dates and employer links. A secondary feed must not overwrite a richer employer record.
2. For each employer distinguish direct board, verified details, no current openings, access restricted, identity review, and failed checks. Keep the previous successful snapshot distinguishable from the latest attempt.
3. Verify the next scheduled pass renews both the detail cache and job store. The initial review found a six-hour success cache. The updated worker makes employer details eligible again after one hour and retains six hours for portal details. Rate-limited sites wait at least a day. The dashboard should distinguish the scheduled interval from the last successful visit.
4. Review additional coverage by employer, using the stable source key. Keep a separate count for verified jobs. Notion research entries must never advance an application stage.
