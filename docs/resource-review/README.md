# RoleTrail V1 source review

**15 December 2026 · Bengaluru** · [Fresh openings](http://127.0.0.1:8765/openings?scope=companies) · [India engineering search](http://127.0.0.1:8765/openings?scope=companies&india=true&q=engineer) · [Source health](http://127.0.0.1:8765/coverage)

## Live check at 19:38 IST

The running dashboard returned **27,993 individual links**, including **24,757** matched to **359** of the supplied records. The India filter returned 5,349 links across the catalog and 4,297 from 189 company records on the list. Of those 4,297, [47 matched “engineer” and had today’s posting date](http://127.0.0.1:8765/openings?scope=companies&india=true&posted_days=1&q=engineer). Across all sources [27 had early-career titles and a posting date within seven days](http://127.0.0.1:8765/openings?india=true&posted_days=7&early=true). The links rerun these filters when opened.

The final verification pass finished all 199 Speedrun candidates and accepted 198. Across employer pages and portals it verified 716 postings from 132 employers. The catalog attributed 687 distinct records to the page feed after merging. Where a board supplied the same posting it retained priority. The job store had 2,163 additional fingerprints compared with the local pre-verification backup. The application count remained zero. Counts can change as sources refresh.

## How to use this release

Start with the company filter for your own list. Clear it to include other employers found through the public boards and portals. The India filter checks the job location, even when the employer has “India” in its name. The date filter uses the publisher's date and hides undated jobs. Early-career titles look for entry-level, junior, trainee, internship and level I wording. Eligibility still needs a review of the posting.

The first table reconciles the original source groups with the live catalog at 19:30 IST, the time of the private Notion snapshot. A match means at least one recent public posting associated by a reviewed board ID, a verified employer page or an exact company label without an identity warning. One employer can have several labels.

| Original group | Records | Now tied to a board | With a recent job | Without a match |
|---|---:|---:|---:|---:|
| Connected | 315 | 315 | 295 | 20 |
| Searchable pages | 511 | 2 | 42 | 469 |
| Previously unresolved | 472 | 12 | 22 | 450 |
| **Total** | **1,298** | **329** | **359** | **939** |

The later Speedrun check added 14 matching links and one matching India link without changing the number of matched company records. The 24-hour window measures when a source returned a job. Publishers can still close, repost or duplicate jobs between checks.

The 939 unmatched records at this checkpoint included 480 indexed without identified openings, 19 with unconfirmed leads, 166 with access limits, 155 needing source review, 74 needing identity review, 25 needing manual research and 20 with a linked board but no current match. Zero matches cannot establish that a company has stopped hiring.

## What was checked

- [Alternate careers review](alternate-careers.md) explains the 472 unresolved records. All received an outcome. 172 had suitable alternate URLs for 306 public checks. The review identified 11 additional boards, a match on an existing board and 33 readable careers pages. Two of those pages also had boards.
- [Employer detail verification](verified-openings.md) explains the initial extraction from the 511. That first pass verified 406 individual URLs from 23 organizations. An additional search for paths across the 473 records without direct links identified 145 more hiring pages. The final company totals include both direct evidence and other sources.
- [Startup review](startups.md) covers 20 companies identified from a social post. Thirteen newly connected employer boards joined three existing boards. Four sites entered the public page watch.
- [Portal review](portals.md) records the original public feed checks. The [independent judge](JUDGE.md) assessed the 16 supplied references and recorded evidence limits. These are dated research notes. The runtime checks above and below supersede preliminary figures.
- [Source materials](materials.md) covers the workbook, private pack, PDFs, event and Instagram material. The [original reference list](original-register.md) documents the first 230 entries. The expanded register has 267 entries including all 16 additions, the separate Speedrun jobs page and the 20 named startups.

## All 16 submitted references

| Key | Individual review | V1 use |
|---|---|---|
| V1-01 | [Rozgar Jobs](portals/rozgar.md) | Manual reference for the posting window and early-career filter. |
| V1-02 | [The Anti Job Board · Dropbox](portals/anti-job-board-dropbox.md) | Use the existing Dropbox employer board. |
| V1-03 | [Aloha on résumé screening](portals/aloha-resume.md) | Résumé checks. The final image required sign-in. |
| V1-04 | [Inroad](portals/inroad.md) | Referral research only. |
| V1-05 | [Crack Cold Email](portals/crack-cold-email.md) | Personalized draft guidance only. |
| V1-06 | [ClanX](portals/clanx.md) | Public feed connected. 26 results in the latest check. |
| V1-07 | [Monid people research](portals/monid.md) | People-search tool. No contact data collected. |
| V1-08 | [EarlyApply](portals/earlyapply.md) | Public feed connected. 728 India results passed the source filters. |
| V1-09 | [Arsh Goyal · 20 startup leads](portals/arsh-goyal.md) | All 20 named employers reviewed and recorded. |
| V1-10 | [Speedrun talent network](portals/speedrun.md) | The separate portfolio board is monitored. Registration stays manual. |
| V1-11 | [GoGetJob](portals/gogetjob.md) | Personal outreach workflow. No résumé submitted. |
| V1-12 | [31 outbound skills](portals/outbound-skills.md) | Gated package. No referral or installation. |
| V1-13 | [Hiring Right Now](portals/hiring-right-now.md) | One reference for two submitted copies. |
| V1-14 | [Canwe job search guide](portals/canwe.md) | Daily review workflow, with final submission under user control. |
| V1-15 | [GetAnyAPI YC W27](portals/anyapi-yc-w27.md) | Startup cohort research. No direct employer feed verified. |
| V1-16 | [The Anti Job Board](portals/anti-job-board.md) | Use as a manual reference for hiring activity. |

## How collection works

The local dashboard schedules employer boards and the public page watch every 60 minutes while running. The separate priority monitor covers a smaller list. The last combined inventory contained 1,615 URLs. It recorded 1,039 readable URLs, five board links, 279 restricted URLs, 270 unavailable URLs and 22 manual destinations. A URL can correspond to several employers or multiple indexed pages. All 1,298 original records are represented. The 549 careers records are a subset of those.

The dashboard reported 375 employer targets. 350 returned jobs, 18 returned empty results and seven were unsupported. All ten feed rows returned jobs, including two Unstop searches and the verified job-page feed. Each row has its own timestamp. An unsupported or empty target is distinct from a failed check. General applications and talent pools are filtered out of Fresh openings.

The page worker checks individual postings after publishing the index. It requires an identifiable employer, a job title and structured posting evidence or role-specific application controls. It prioritizes new links and revisits the oldest eligible details first. A successful employer detail is eligible after one hour. Portal details and Remotive use six-hour caches. Publisher restrictions and rate limits trigger a longer pause. JavaScript-only, gated, removed or ambiguous pages may stay unresolved. No forms are submitted in this workflow.

## Where the evidence lives

The local workspace's private folder contains the following reports. They can change after the next scan.

| File | What to look for |
|---|---|
| `employer-openings.csv` | Every original company, the number of recent links, a sample posting, source URL and review note. |
| `all-source-checks.csv` | One row per starting URL with timestamp and public-page status. |
| `alternate-careers.csv` | Reasons and candidate checks for the 472 records. |
| `indexed-careers.csv` | Additional paths tested where no direct link was captured. |
| `page-verification.csv` | Current checks for employers without board connections, including four startup additions. |
| `portal-verification.csv` | Counts for individual public portal job pages. |

The private Notion database has 2,164 entries with distinct keys. It contains 1,298 company records, 267 resources, 179 materials, 60 workflows, 359 company results and one India engineering review. The Notion entries are dated snapshots. The local dashboard remains the current jobs database. A Notion result is a research record and makes no changes to the application tracker. See [source coverage](../source-coverage.md) for the collector configuration.

The focused regression run passed 340 checks on the first pass. The 390-pixel directory check timed out during browser startup and passed when rerun alone. Two workspace-shell checks were skipped because the Python Playwright package was unavailable. The Fresh openings mobile and desktop checks ran in Chrome, including search filters, safe text rendering and pagination.
