# Source coverage in the local V1 pilot

Use the address printed by the V1 launcher. The local copy also records it in
`private/dashboard-url.txt`. All paths below are relative to that address.

## First activation

Run setup from the [V1 setup guide](v1-setup.md) and activate the project
environment. From the repository root run the following command once.

```powershell
python -m jobfinder.source_watch --enable
```

This initializes the local company registry from the public source files,
including reviewed alternate paths in `data/targets/public_career_sites.json`.
It requires no previous scan history or private spreadsheet. It leaves existing
reviews and the original group snapshot intact. The command makes no requests
to employers. In the running dashboard, enable **Employer boards** under
**Schedules** and choose 60 minutes. Pausing that schedule also pauses the
next page check. Account-based collection and delivery have separate controls.

On the first complete website scan, RoleTrail creates its own private
`company-search-coverage.csv` from the index and mapped boards. Each installation
has its own baseline. The original group split will appear after that scan.
Use **Source health** to check both the board results and actual company
matches. **Careers pages** is a subset of all company records.

## Morning review

Start with **Fresh openings** at `/openings?scope=companies`. Select India
locations or search for a role, company, city or source. Open the original role
from the result. The view shows distinct public posting links seen within 24
hours. First seen, last seen and the publisher's date can differ.

1. Open **For you** at `/jobs` for matches and listings needing review. Check
   the employer's own posting before applying. The saved profile controls
   recommendations. If the professional start date is missing, roles with an
   experience requirement may need manual review.
2. Open **Source health** at `/coverage`. Check the timestamp, filter for India,
   and inspect any empty, partial or failed results. The original-target filter
   appears when a local baseline exists in `private/coverage-baseline.json`.
3. Use the home search or **Search everything** at `/search`. Try `Java Bengaluru`,
   then switch between Jobs, Unverified leads and Site text. Use **Resources**
   at `/resources` for the original directories and per-company checks.
4. Use **Schedules** at `/collection` to view the next check, change the interval
   or pause employer collection. **Priority monitor** at `/monitor` runs
   independently and can check selected employers more frequently.

## Automatic checks

The local V1 pilot uses **Employer boards** every 60 minutes. In a new workspace
choose this interval in Schedules and enable the source. The first run is due
immediately. The interval is measured between starts. For example, a scan
starting at 09:00 and finishing at 09:12 is due again at 10:00. The scheduler
polls every 30 seconds. Overdue checks resume after wake or sign-in. Overlapping
board scans are prevented and a long run leaves at least five minutes before
another full board check. A separate timer starts website checks even during a
board scan. Each page pass finishes or checkpoints before another can start.

If at least five boards and one quarter of the inventory fail with connection
errors, timeouts or upstream 502–504 responses, the collector can retry those
boards once after 15 minutes. It skips the retry close to the next full scan.
Other failed runs use backoff. A busy worker retries after five minutes.
Source health keeps each board's own observation time during a retry. The
website report separates fresh checks, cooldowns and manual destinations.
The underlying URL receipts are in `private/all-source-checks.csv`. A site
can be readable without providing any current individual listings. Scheduled
checks skip secondary description requests and model calls. No job
applications or external messages are sent by the employer collector.

## Windows sign-in

After initial setup, enable the board and website schedules as described
above. From PowerShell in this checkout, run the sign-in installer once.

```powershell
.\tools\install-local-session.ps1
```

The Windows task runs immediately and whenever this user signs in. It uses
the existing virtual environment, limited rights and an interactive logon.
It stores no password. It supervises the dashboard, collector and priority
monitor independently. The priority monitor runs in preview mode. Existing
inbox schedules retain their own opt-in settings. Keep the PC signed in,
awake and online for continuous checks.

Open **Start RoleTrail.cmd** to open the existing dashboard. Closing the tab
leaves the session running. Source health shows the worker status. The
following commands inspect the task and the active process locks.

```powershell
.\tools\install-local-session.ps1 -Status
.\.venv\Scripts\python.exe -I tools\local_session.py status
```

Use `stop` in place of `status` to end the current session until the next
launch or sign-in. Use `.\tools\install-local-session.ps1 -Remove` to stop
and unregister this checkout's task. Other checkouts have separate tasks.
For startup failures check `private/supervisor.log` and the individual
`private/*-session.log` files. Keep local receipts and logs private.

## Searching beyond connected boards

The local owner workspace opts into wider collection with the file
`private/company-review/enabled`. When enabled, the employer schedule also
checks Jobs in BLR, We Work Remotely, Remote OK, ClanX and EarlyApply. Remotive waits at least
six hours after a successful response. Unstop and the enabled Himalayas feed
keep their own entries. The **Check boards and feeds** button runs the due
feed and employer checks. Each entry keeps its own timestamp.

The website worker runs independently on the same configured interval, measured
from its start. It checks all primary and alternate company URLs and public
job-search, startup, portfolio, agency and employer destinations. Reviewed
links for register entries originally missing a URL are in
`data/targets/agency_sites.json` and `data/targets/resource_employers.json`.
These are search starting points. Some are recruiting homepages. A shared
domain or page match alone never connects a board or creates a saved job.

The worker respects robots rules, checks a limited number of related hiring
links and retains a local snapshot. It does not log in, render JavaScript
applications or bypass access restrictions. Restricted and throttled addresses
wait at least a day before retrying. Manual portals stay in the directory.
Jobs in BLR uses its separate public listings connector. Website checks count
the original URLs, and one URL can lead to several searchable pages. See
`private/all-source-checks.csv` for the result and timestamp of each URL.

On successful publication, the verifier checks newly discovered individual job
links before revisiting older details in time order. Employer detail pages
become eligible after one hour. Public portal details use a six-hour cache.
Each pass can check up to 300 eligible links per employer host, 200 on
Speedrun or 32 per other portal host. A later pass picks up any backlog. Verified roles go into the
public job catalog through the standard importer. If a broad scan owns the
database reservation, the page worker queues the snapshot and retries the
local import after a minute, without repeating the network requests.
The dashboard exposes the latest verification receipt. Compare
`private/page-verification.csv` with `private/employer-openings.csv` to see
which records have fresh, usable links. See [the source review](resource-review/README.md)
for the initial results and examples.

Search reads the latest local index. It does not send the query to websites.
Jobs are public saved listings subject to availability checks. Unverified
leads are posting links extracted from public pages, limited to 300 per page.
Search removes matches to saved jobs by URL or stable posting ID. Text snippets
are partial and may be out of date. Recheck the employer, date and eligibility.
The seven CSV registers include historical records, references and descriptions
of original materials. Searching a description does not search private original
attachments, mail or account data.

## Reading the numbers

A target is a configured employer endpoint. Searches across several keywords
or cities on one endpoint count once. A replacement endpoint and a retired
one can both appear. A quarantined board stays visible as **Unsupported** and
is skipped before any network request.

Board counts describe usable listings returned in the last check. India counts
come from published location text. They cannot establish work authorization
or eligibility. Search feeds are counted separately. Results can overlap across
sources. The job catalog combines saved observations over time and applies
identity, availability and location rules, so its size can differ from the
sum of current source counts.

An empty response means a source answered without usable current listings.
A failed source could not be checked reliably. Partial results preserve good
listings when part of a source failed. The latest completed report is stored
locally in `private/coverage.json`. Check the individual row timestamps after
a targeted retry. The last full check time remains unchanged.

## Local commands

In the V1 checkout with the virtual environment active, use one of these
commands as needed.

```powershell
python -m jobfinder.coverage
python -m jobfinder.coverage --audit-only
python -m jobfinder.coverage --target greenhouse:okta
python -m jobfinder.coverage --target jobsinblr
python -m jobfinder.source_watch
python -m jobfinder.source_watch --missing
python -m jobfinder.source_watch --publish
python -m jobfinder.source_watch --verify
python -m jobfinder.collection --status
python -m jobfinder.monitor status
```

The public coverage command saves listings by default. Audit-only updates
the source report and run receipt without adding jobs. Targeted checks accept
only active IDs from the local inventory. Unstop runs the software and AI
engineering searches. The pilot enables the optional Himalayas search with
`JF_HIMALAYAS_ENABLED=1` in the private `.env`. Adzuna and Careerjet require
separate credentials for broad discovery.

## Company coverage

The 1,298 company labels in `resources/companies.csv` include 549 careers
links, 746 organization links and three direct board links. With alternate
links there are 1,339 distinct URLs. Labels can share websites and companies
can publish separate job feeds. Some targets also come from other resources.
Use [Companies](http://127.0.0.1:8765/resources?group=companies) and filter by **Connected** to
see the latest counts. The **Source health** link opens the relevant board.

The one-time audit reads the supplied public websites, checks their robots
rules, and follows bounded hiring links within the same organization. The
second pass retries a transient failure or checks one more hiring link.
The optional directory checks compare exact normalized names against public
Greenhouse, Lever and Ashby listings. They generate candidates only. A name
match can belong to an unrelated company. Review employer domains, listing
content and shared links before adding any endpoint.

```powershell
python -m tools.review_company_sources
python -m tools.review_followups
python -m tools.review_public_boards
python -m tools.reconcile_sources
```

The first three commands resume from private receipts. To repeat a new
research pass, preserve the website index, its lock and the enabled marker.
The separate source_watch command checks all eligible pages. Its --missing
option checks only new URLs and --publish rebuilds the index offline.
After a manual page scan, --verify checks details and imports validated jobs.
The scheduled page worker runs both phases automatically.
The last command runs offline. It joins those receipts to the latest local
source report, publishes the dashboard mapping, and exports snapshots in
`private/company-coverage.csv` and `private/current-source-health.csv`.
The dashboard reads fresh board counts from Source health between exports.

Reviewed endpoints live in `data/targets/extra_boards.json`,
`data/targets/alternate_boards.json` and `data/targets/social_boards.json`. Each has a
provider, token, company and evidence URL. Workday also needs the shard and
site, Oracle needs the public candidate site number, and static listings need
a verified HTTPS page. Hourly, manual and selected checks share one inventory.
Board identity research, account logins and private portals stay outside this
schedule. Public page snapshots refresh separately as described above.

Static listings cover one visible results page per company. Oracle returns
the newest 100 requisitions. Workday searches configured locations. SmartRecruiters
checks India listings and confirms up to 12 new posting links per employer
per run, reusing matching links from the local jobs table. A partial result
can therefore grow over several hourly checks. An empty search does not imply
that the employer has no openings elsewhere.
