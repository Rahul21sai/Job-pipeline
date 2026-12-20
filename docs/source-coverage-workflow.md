# RoleTrail V1 source coverage

The dashboard counts employer records with a matching individual posting observed in the last 24 hours. A board can be healthy and return zero openings. A listing observed today can have an older publication date. One board can serve several reviewed employer names, and an employer can have several boards. Counts for boards, career URLs, company records and individual jobs are separate measures.

## Discovery and matching

1. The local company register supplies names and candidate URLs. A directory match is a research lead. Check the employer identity, public hiring URL, sample titles and posting destinations before activating a board.
2. The local board sweep reads the reviewed registries in `data/targets`. An employer key includes the platform and tenant. The registry preserves the case expected by each vendor and suppresses duplicate tenants. Regional Oracle sites use an approved region and site number. Workday supports explicit country searches in addition to the profile cities. India results must match their location. A separate global search can cover employers that use internal location codes.
3. Employer pages that list Darwinbox roles can supply titles and individual posting URLs directly. Only the reviewed company pages are requested. Repeated titles with distinct tenant and posting IDs remain separate. When a later page fails, the earlier results remain available with partial status.
4. The independent public page watcher includes `public_career_sites.json` alongside local sources. The watcher honors access restrictions and retry windows. Its index, Crawl4AI results and link candidates are separate from the verified job catalog. Details require employer evidence, an individual role and an application path or job schema. When present, issuer dates, expiry and locations are read from JobPosting markup.
5. `tools.reconcile_sources` maps reviewed names and explicit aliases to board IDs. A parent company search can remain separate from a division when there is no reliable division identifier. The matching engine also checks exact company names and current page receipts.
6. Fresh openings excludes closed, expired, historical, inaccessible-link and out-of-window results. The local preview shows a labeled sample during a slow rebuild, checks freshness again, and refreshes automatically. It never contributes to ingestion, alerts or reporting.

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
