# What the employer pages established

A company link establishes where to look. A searchable page can describe a
company, list job families, or link to a hiring platform. Only the individual
job page is evidence for a verified opening in this report. Verification means
the employer or its hiring platform published the vacancy at the time of the
check. It cannot establish whether recruiters are still accepting candidates.

## Initial employer review

On 15 December 2026 the local search index contained **511 company records**
with searchable pages and no connected feed in that cohort. We found direct
posting links for 38 of those records. The other 473 had no qualifying direct
link in the indexed pages. JavaScript-only boards, incomplete captures and
employer homepages can all produce this outcome.

| Result from the initial company cohort | Count |
| --- | ---: |
| Company records with at least one verified opening | 26 |
| Company records with inconclusive detail pages | 6 |
| Company records with restricted access | 5 |
| Company records held for identity review | 1 |
| Company records with no captured posting link | 473 |
| Unique direct links discovered | 762 |
| Unique detail checks attempted | 519 |
| Readable job detail pages | 455 |
| Verified postings with JobPosting data | 263 |
| Verified postings with matching titles, role details and application controls | 143 |
| Unique verified posting URLs | **406** |

The 406 URLs represented 23 hiring organizations. The company register contains
aliases, so summing counts for different spellings of Luxoft or Slack would
overstate the number of vacancies. A single source can also overlap a previously
connected hiring feed. The count here is for distinct verified URLs before any
cross-feed reconciliation.

Of the 519 attempts, 38 were unavailable, 20 redirected, four triggered an
access restriction and two were gone. A restriction also paused remaining
requests to the affected host. Ten links attributed to Modis led to an Experis
recruiting site and were withheld because those roles could belong to clients.

## Separate public portal check

Seven portal indexes provided 330 candidate links. The first bounded check
examined 165 details and found 43 postings with an explicit hiring organization
in structured data, including 13 on Jobspresso, 13 on Remote.co and 17 on
Remotive. This brought the first combined publication to 449 posting URLs
across 62 named employers. The remaining 136 portal URLs were queued for
subsequent refreshes and 29 were on cooldown. A portal's structured description
does not confirm the vacancy independently on the employer's own website.

## Examples inspected

- [CIS QA Intern](https://career.cisin.com/job/qa-internship-jobs) and
  [Java Developer Freshers](https://career.cisin.com/job/java-developers-jobs-for-freshers)
  supplied structured role descriptions and Indore as the work location.
- [Avaamo Applied AI Engineer](https://avaamo.ai/career/applied-ai-engineer)
  supplied a role heading, responsibilities and an application control.
- We retained the employer name Plaid for its global roles. A source labelled
  “Plaid India” does not establish an Indian location. For Slack jobs published
  under Salesforce, the tenant, title and structured employer must all agree.

## Recurring checks and limitations

After a page-index publication, the verifier reconciles the current indexed
owners with the live source trails. It processes only direct links from the
index. It checks the posting title and, when supplied, the canonical URL,
hiring organization and deadline. A page with competing structured postings,
an expired deadline or a closure message is held back. A general “Apply”
link alone is insufficient. Public job portals also need an identifiable
employer in structured posting data.

The verifier uses the existing public HTTPS review transport, checks robots
rules, limits global concurrency to seven, and serializes requests to each
host. It does not execute scripts, authenticate, bypass restrictions, follow
detail redirects or submit forms. It caches readable employer details for one hour and portal details for six hours,
backs off restricted hosts for at least a day and honors longer retry windows.
The next run picks up unseen URLs before rechecking old ones. A missing
location stays empty. Job pages can change between checks.

The private output for ingestion is `company-review/verified-jobs.jsonl`.
The initial company receipt is `page-verification-initial.csv`. Current company
and public portal outcomes are kept in `page-verification.csv` and
`portal-verification.csv`. Each row includes its check time, number of links,
checks, confirmed postings, restrictions, remaining work and outcome details.
Raw captures, caches and per-company receipts stay in the private directory.
