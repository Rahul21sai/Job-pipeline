# Alternate careers review, 15 December 2026

The initial company coverage report had **472 unresolved company labels** after excluding Connected, Potential openings and Page indexed. The first pass found 11 new public boards with postings, one existing Amazon board match and 33 readable careers pages. Lucidchart and Techwave Consulting have both a page and a board, giving **43 distinct newly matched labels** and **429 still unresolved**.

| Outcome | Labels | Interpretation |
| --- | ---: | --- |
| Public employer board | 12 | 11 verified through the existing adapters, plus Amazon India mapped to Amazon |
| Additional careers page | 31 | Public hiring content available for text search |
| Restricted | 209 | Prior or current access restriction, robots policy, unsafe destination or rate limit |
| Unavailable | 76 | No usable response from an alternative path |
| Identity review | 74 | Shared link or conflicting employer domains |
| Unconfirmed page | 45 | A page loaded without sufficient public hiring content |
| No independent link | 25 | Redirects, parked domains or ownership changes needing confirmation |

These are review outcomes. The next search-index publication and source scan determine dashboard counts. A page may describe hiring without listing any open roles.

## How the links were checked

The review used the supplied company links, earlier observations, company aliases and previous public board checks. The company CSV records a reason for all 472 labels. There were **306 alternative URL checks across 172 labels** from 13:23 to 13:29 UTC. The other labels were assessed from existing evidence and independently documented boards. Previously blocked pages were left alone. The public page checker uses robots policy, an origin-specific delay, public-address validation and at most eight concurrent requests. No account access, application submissions or job database changes were involved.

On the supplied employer domain the checker considered linked hiring pages, the root of broken careers links and common careers or jobs paths. A cross-domain move needed an observed employer redirect or separately established public careers site. For example, [Citi India](https://jobs.citi.com/location/india/27866/1269750/2/1) and [Snap careers](https://careers.snap.com/jobs?lang=ta-IN&location=Mumbai) supplied public careers content. The [SAP jobs search](https://jobs.sap.com/en/jobs/?location=Bengaluru) returned a restriction and [Oracle careers](https://careers.oracle.com/en/sites/jobsearch/jobs?hl=en-IN) had a robots redirect requiring review.

Only reviewed pages with a matching public capture and readable content were retained. The audit excluded a merchant listing at IndiaMART, a discussion tag at DEV, career guidance at Buddy4Study, and a Jio error page. The publisher reuses 27 captured child pages under their precise careers URLs. Those 27 derived receipts do not represent new network requests.

## Verified boards

Each probe used the V1 adapter with the displayed location filter, where applicable. Counts are a snapshot of one filter per board. They can change between checks and overlap existing jobs. The usual scheduler uses the configured city list.

| Employer and evidence | Filter | Postings |
| --- | --- | ---: |
| [DoorDash India](https://job-boards.greenhouse.io/doordashindia) | India board | 13 |
| [Lucid Software](https://lucid.co/careers) | All board listings | 18 |
| [Sprinto](https://jobs.lever.co/Sprinto/) | All board listings | 24 |
| [Abbott](https://abbott.wd5.myworkdayjobs.com/abbottcareers) | Mumbai | 53 |
| [Accenture](https://accenture.wd103.myworkdayjobs.com/AccentureCareers) | Bengaluru | 216 |
| [Autodesk](https://autodesk.wd1.myworkdayjobs.com/Ext) | Pune | 1 |
| [Broadcom](https://broadcom.wd1.myworkdayjobs.com/External_Career) | Bangalore | 66 |
| [Expedia](https://expedia.wd108.myworkdayjobs.com/search) | Gurgaon | 9 |
| [Gartner](https://gartner.wd5.myworkdayjobs.com/EXT) | Gurgaon | 42 |
| [PayPal](https://paypal.wd1.myworkdayjobs.com/jobs) | Bangalore | 31 |
| [Techwave](https://www.techwave.com/join-us/) | Bangalore | 1 |

[Amazon India](https://www.amazon.jobs/en/) already had an adapter. The [Optimizely careers site](https://careers.optimizely.com/) led to a SmartRecruiters board with no India results in this probe. The Greenhouse xAI endpoint returned HTTP 404. Neither entered the new board list.

## Evidence and repeatability

- The [review tool](../../tools/alternate_careers.py) reads the unresolved labels from the local coverage CSV. Run with `python -m tools.alternate_careers --report-only` to rebuild the local report from saved observations against that input snapshot. The current coverage export may change after integration.
- The [board register](../../data/targets/alternate_boards.json) records the employer, provider, tenant and evidence for each successful probe.
- The local private directory holds alternate-careers.csv, company-review/alternate-sites.json and company-review/alternate-observations.jsonl. Each approved seed has a saved public page under company-review/live-pages. Captures are excluded from the public report.
