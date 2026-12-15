# RoleTrail resources

[Engineering specification](../ENGINEERING.md) · [Workflow register](workflows.csv) · [Source register](resources.csv)

These files give a new engineer the public facts and reusable decisions from the shared project materials. They are a December 2026 research snapshot. They require no keys and start no jobs. The [engineering specification](../ENGINEERING.md) controls architecture and release priorities.

## Choose a dataset

| File | Rows | How to use it |
| --- | ---: | --- |
| [Companies](companies.csv) | 1,298 | Filter by `source_categories` for hiring pages and check `review_flags` before trusting a domain. |
| [Historical openings](historical-openings.csv) | 29 | Test imports and ID resolution. Recheck a role on the employer site before using it. |
| [Board checks](board-checks.csv) | 21 | Inspect the original endpoint, date, status and row count. Do not automatically schedule these URLs. |
| [Funding signals](funding-signals.csv) | 21 | Group news by `review_group`, verify the event and look for a real careers page. |
| [Resource register](resources.csv) | 267 | Filter by workflow, category and evidence. Includes the original 230 entries, 16 unique additions, the Speedrun portfolio board and 20 startup links from X. |
| [Source materials](source-materials.csv) | 179 | Trace company lists, image groups, historical briefs and documents to the usable lessons. Restricted originals are represented by descriptions. |
| [Workflows](workflows.csv) | 60 | Filter by area and status. Each row includes trigger, setup, result, recovery, related IDs and a code path when implemented. |

Read CSVs as UTF-8 with a header row. Empty fields mean unknown or inapplicable. Dates use the recorded time zone where available. All source ratings are historical. Public URLs have been checked for format. Live availability remains unverified. Do not add row counts across these files as distinct companies or live jobs.

## Start with an offline import

After installing dependencies from the repository root, run these commands in a fresh local checkout with hosted mode off. Use an unused filename for the first run. The separate database keeps historical leads out of your regular catalog. The commands work in an activated Python environment on Windows, Linux or macOS.

```sh
python -c "from pathlib import Path; Path('private').mkdir(exist_ok=True)"
python -m jobfinder.leads --db private/resource-review.sqlite import resources/companies.csv
python -m jobfinder.leads --db private/resource-review.sqlite import resources/historical-openings.csv
```

Expect **1,298 employer records** and **29 opening evidence records on 28 pages**, with zero skipped. Repeat both imports. Each should add zero. The dashboard uses its normal database and will not display this isolated replay. Only these two files use the research import schema. Keep the others as lookup tables. To bring reviewed records into your own workspace, use its research import and verify each eligible employer posting before promotion.

**Identity exercise.** Find the two Superbuilt entries on a single page. Preserve their different posting IDs. Find the slice funding references, compare both articles and keep the candidate event separate from job openings. Neither case should trigger an application or email.

## Data lineage and limits

| CSV | Coverage | Interpretation |
|---|---|---|
| `companies.csv` | 1,298 organization and brand labels with 1,339 distinct HTTPS links | Derived from 1,497 employer/website pairs. Six links were excluded, including four with non-ASCII punctuation, one HTTP-only link and one fragment variant. Normalize case and whitespace, group exact labels and retain minor name variants sharing a URL as aliases. These labels can still represent the same employer. |
| `historical-openings.csv` | 29 dated role observations on 28 public pages across 21 employers, 8–9 December 2026 | A snapshot of employer and job board references. Preserve the two Superbuilt AI posting IDs on one shared careers page. Missing publication dates remain blank. Reopen the employer posting to confirm status, location and eligibility. |
| `board-checks.csv` | 21 checks on 8 December 2026 UTC, including two overlapping Amazon searches | Nineteen nonempty results, one empty board and one HTTP 404. A blank row count means no usable count. These figures measure responses to the listed requests. They cannot establish how many jobs are open today. |
| `funding-signals.csv` | 21 Entrackr and Inc42 article links from 3–8 December 2026 | Twenty provisional review groups include two accounts of the same possible slice financing. The file includes plans, a weekly roundup and a venture fund. Confirm events independently before making claims. |

In `companies.csv`, `source_ids` holds the primary link's host. `source_categories` classifies the link by URL pattern. `aliases`, `alternate_urls` and `review_flags` use a pipe separator. Inspect `multiple_hosts` and `shared_link` before attributing a job to an employer. The research importer reads the primary URL, aliases and source fields. Alternate URLs and flags stay in the CSV. Treat all links as unverified. Review employer identity and access terms before enabling a source.

The employer data has 549 primary careers URLs, 3 board URLs and 746 organization links by URL pattern. **213 labels need extra identity review** because of shared links or multiple hosts. These are normalized labels, so aliases and subsidiaries may still overlap. The existing [company list](../data/targets/companies.json) and [board registry](../data/targets/ats_map.json) remain independent inputs. They overlap with these extracts.

**Workflow coverage.** P01–P51 map to baseline code paths. A configured integration may be inactive. P11 live X search is off for V1 and P48 stays in preview. The later proposals include [one-time submission on compatible Lever forms](../docs/v1-setup.md#submit-one-approved-lever-application) (P56), interview practice (P57) and local backup (P59). A portal attempt requires the applicant’s separate approval of that completed form. All listed source paths are relative to the repository root.

## Find a reference by responsibility

Use [the resource register](resources.csv) to find sources by `workflow`, then read `evidence` and `use` before opening a link. The register contains **267 references and ideas, including 201 distinct URLs**. An empty URL indicates a concept, named lead or capability without a recorded link. The local page watch reads selected categories when enabled. The [V1 review](../docs/resource-review/README.md) explains the checks for each new resource.

| Workflow | Start here | Decision or test |
| --- | --- | --- |
| Coordinator | [Job-finder predecessor](https://github.com/Rahul21sai/Job-finder), [career-ops](https://github.com/career-ops-hq/career-ops), [AI Job Search](https://github.com/ai-job-search-dev/ai-job-search), [six specialists](https://github.com/piyush-eon/multi-agent-ai-job-hunter), [JobSync](https://github.com/Gsync/jobsync) | Keep one vacancy history and one next action. Replay a request after restart and check for duplicate work. |
| Job boards | [Greenhouse](https://developers.greenhouse.io/job-board.html), [Lever](https://github.com/lever/postings-api), [Ashby](https://developers.ashbyhq.com/docs/public-job-posting-api), [Himalayas](https://himalayas.app/api), [Jobs in BLR](https://jobsinblr.in/software-engineer-jobs/?exp=1-3), [JobSpy](https://github.com/speedyapply/JobSpy) | Use configured employer boards first. Test India eligibility and reconcile overlapping saved results with the original posting. Compare aggregator fields without importing a scraper. |
| Employer research | [YC Bengaluru](https://www.ycombinator.com/jobs/role/all/bengaluru), [Antler](https://careers.antler.co/jobs), [Entrepreneurs First](https://portfolio.joinef.com/jobs), [SOSV](https://sosv.com/portfolio/), [Bengaluru startup map](https://www.bangalorestartupmap.com/), [VishnuAI](https://www.vishnuai.in/ai-job-roles) | Follow a company to its own hiring page. The ten portfolio URLs cover eleven programs because IndieBio and HAX share a directory. A company can have zero relevant jobs. |
| Social intake | [Entrackr](https://entrackr.com/report/weekly-funding-report), [Inc42](https://inc42.com/tag/funding-galore/), [Instagram example](https://www.instagram.com/reel/DgsOMSaNudZ/), [X example](https://x.com/Vasu_Devs/status/2051770363986825224) | Preserve the publication link, date and channel. Two reports on one round should belong to one review group, keeping both URLs and creating zero vacancy alerts. |
| Résumé and ATS | [ResumeSkills](https://github.com/Paramchoudhary/ResumeSkills), [Reactive Resume](https://github.com/reactive-resume/reactive-resume), [Dossier](https://dossier.aien.me/) | Check claims against a private master. Verify extraction order in the exact exported PDF. |
| Applications | [AIHawk](https://github.com/pillow34/aihawk), [ApplyPilot](https://github.com/ibarrajo/ApplyPilot), [PrepKit](https://prepkit-arsh.web.app/#/guides) | Keep the reviewed document, employer handoff and actual submission separate. A preview leaves the submitted count unchanged. |
| Cold email and agencies | Choose the `Cold email` workflow and filter the category to `Agency` or `Workflow idea`. | Verify the agency’s own candidate channel. Draft one specific request with one genuine proof point. A directory entry alone cannot authorize a send. |
| LinkedIn and referrals | [TechReferrals](https://techreferrals.in/), [Aarivi](https://aarivi.com/), [profile walkthrough](https://youtu.be/_HQa19zR6Do) | Verify the requisition. Let the applicant choose a contact and send the message. Keep the resulting action distinct from an application. |
| Interface and deployment | [Design guide](../DESIGN.md), [research notes](../docs/research-decisions.md), [specialist checks](../docs/agent-team.md) | Use the checked-in design and real state for saved views, keyboard controls, failure visibility and reviewed actions. Original design-account access is optional. |

**How to interpret the registers.** `documented` identifies a behavior or reference in project documentation. `prior_review` and `partial` describe earlier research, including selected video or transcript sections. `manual` means a research link. `lead` requires verification. `unavailable` records a past access failure. Keep `excluded` claims out of scoring. Only a current source run and its receipt can establish collection health.

[Source materials](source-materials.csv) indexes private documents, the earlier monitoring brief, company lists, examples and image groups by safe labels. The 137 screenshots include 136 distinct file hashes. Multiple frames can still represent one post. Raw documents, private repository links, contacts, résumés and account credentials stay outside this public handoff.

For reconciliation, `R8` through `R229` refer to the original resource worksheet and `S8` through `S153` to its source-files worksheet. Each appears once across the two CSVs. A space joins repeated references in one record. Other identifiers mark additional project material. The original agents worksheet maps to the coordinator and six specialists. Employer research and interface work are shared tasks. The separate employer and board files cover the worksheet directories. Counts refer to source records and can overlap across datasets.
