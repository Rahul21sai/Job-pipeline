# V1 release review

**15 December 2026** · Base commit `65fe57a` on `rahul` · [Architecture](v1-workflow-architecture.md) · [Workflow catalog](workflow-catalog.md)

The review covered the changes to employer discovery, public page collection, the local dashboard and the boundary between research and job records. The [resource review](resource-review/README.md) records the initial data checks. The following findings and regression tests concern the code that produced or displayed those results.

## Standards

[Contribution rules](../CONTRIBUTING.md) require shared discovery behavior, distinct timestamps, deterministic eligibility, failure receipts and private local state. [Engineering guidance](../ENGINEERING.md) defines job identity and expiry expectations.

| Finding | Resolution | Regression evidence |
|---|---|---|
| Exact deadlines were reduced to dates. A cached result could survive beyond the closing time. | Preserve the timestamp, invalidate old verdicts and apply the same deadline in verification, feed and dashboard reads. | [Verifier checks](../tests/test_verified_pages.py) and [catalog checks](../tests/test_employer_jobs.py) |
| URL reuse could transfer a previous employer alias to a different job. | Match role and employer evidence and compare location and publication date when available. Check that each employer label belongs to the current register. | [Employer matching](../tests/test_employer_jobs.py) |
| A later portal copy could replace a first-party listing or erase its expiry. Conflicting source IDs could leak into partial batches. | Prefer employer records, retain known deadlines and withhold conflicting identities. Normalize supported Ashby and Lever destinations. | [Discovery integrity](../tests/test_discovery_integrity.py) |
| Changed page totals could produce false success. | Keep valid results and report incomplete SmartRecruiters pagination as partial. | [Adapter cases](../tests/test_discovery_integrity.py) |
| A collector lock journal appeared among untracked files during a live run. | Exclude SQLite journal suffixes. Keep private receipts, database files, applicant materials and personal workspace links out of the release. | [Repository exclusions](../.gitignore) |

The verifier still brings employer matching, board fallback and portal rules together in one inventory step. Add a failing fixture for each new exception, especially where a shared careers site recruits for several companies.

## Spec

The requested outcome is an hourly search for real vacancies across the supplied register, with source health and a workflow map. Employer identity, readable pages, job evidence and application status are separate measures.

| Finding | Resolution | Regression evidence |
|---|---|---|
| The previous local setup depended on an ignored baseline CSV and four local URL lists. | Offline activation builds company mappings from public registers. The first completed index creates the baseline. Private additions merge with public paths without duplicate requests. | [Clean activation and first posting](../tests/test_source_activation.py) |
| A currently empty or failed board could prevent a company from being checked through a second public source. | Allow individual page fallback only when all mapped boards have a current negative result and the employer identity is unambiguous. Keep the board's own receipt. | [Fallback tests](../tests/test_verified_pages.py) |
| An import could remain queued behind a concurrent broad scan. | Retry the saved snapshot under the page lock. Delay the employer export until successful import. A stopped or replaced snapshot cannot be resumed by a stale retry. | [Busy and restart tests](../tests/test_source_activation.py) |
| A successful feed-only retry returned failure. Missing verification could exit successfully. | Check requested source IDs across feeds and boards. An incomplete manual verification now reports an actionable failure. | [CLI cases](../tests/test_source_activation.py) |
| Site and board totals obscured how many employers actually matched a job. | Show matched and unmatched counts by original group for all records and for the careers-page subset. Omit the original breakdown if the baseline does not match the current register. | [Coverage checks](../tests/test_company_match_coverage.py) |

## Remaining boundaries

- The pilot's original 1,298 records include 549 careers-page records. At review time, 359 records had a recent match, including 201 careers records. Other records remain under review or monitoring. Availability, identity, publisher terms and listing accessibility limit further coverage.
- A local dashboard must remain running for its scheduled loops. The priority monitor is a separate process. Hosted deployments do not inherit the private collector.
- A Notion research snapshot can lag the local catalog. No hourly Notion write is implied.
- This review exercised synthetic application paths. It did not send email, submit applications or test a real employer's submission endpoint.
