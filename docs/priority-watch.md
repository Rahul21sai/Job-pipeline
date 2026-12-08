# First-detection alerts

Use the broad daily scan to assess eligibility. Use this watcher for up to five selected employer boards you especially care about. It watches the public board directly, remembers every posting it sees and alerts on new SDE or AI title matches. A title match is a lead. Check the full job description, work authorization and experience requirements before applying.

## Run it

From the repository root, using the project virtual environment:

```sh
python -m jobfinder.watch --list
python -m jobfinder.watch --board greenhouse:databricks --board ashby:notion
```

The second command reads those boards, saves a silent baseline to `data/priority-watch.db`, and exits. Subsequent runs print matching changes. Preview is the default and maintains local state without sending messages. Keep using the same database. The employer board registry controls which tokens can be selected. The website must still serve a valid complete snapshot each time.

To deliver new alerts, use your own Telegram bot and private chat ID in local `.env`. Never paste them into a command, chat or repository. Select that private chat explicitly and test that you control it. The configured bot only sends when you include `--send`.

```sh
python -m jobfinder.watch --board greenhouse:databricks --board ashby:notion --send
```

The default interval is daily. Schedule the command once daily on your always-on machine with Task Scheduler or cron. Where you have confirmed a specific board permits a shorter interval, set the interval on the baseline **and** on scheduled invocations. A fifteen-minute example for cron appears below. Replace the working directory and virtual environment with your absolute paths. Keep the job database on persistent storage. No background schedule is installed by this command.

```cron
*/15 * * * * cd /absolute/path/to/Job-finder && .venv/bin/python -m jobfinder.watch --board greenhouse:databricks --interval-minutes 15 --send
```

Each board has a persistent minimum interval. The built-in floor is fifteen minutes. An earlier existing reservation remains effective if you later shorten the interval. A 429 defers all selected boards on that provider until the later of the configured interval or Retry-After. A missing Retry-After defaults to one hour. Redirects, incomplete snapshots and malformed job lists do not overwrite the last successful snapshot.

## What an alert means

- **First observed** is your local detection time in UTC. **Employer publication** uses a source-supplied publication timestamp where available. A Greenhouse edit timestamp or a Lever creation timestamp does not establish publication.
- The initial snapshot, known backfills, older postings, expired jobs, previously seen IDs and non-target roles stay silent. A long interruption starts a fresh baseline. Identity uses the board plus the employer posting ID, falling back to the public job URL. Separate openings with identical titles can both appear.
- Fresh-looking changes without an employer publication date remain visible in preview. Add `--include-undated` with `--send` if you want to receive those too. An undated row can be an older listing that the board just added. The message distinguishes these observations.
- The market label describes the posted location. Startup, Fortune 500 and high-pay labels require reviewed evidence. These labels do not establish sponsorship, residence eligibility or compensation for a different role.
- Each successful scan sends at most five alerts per board. Additional live candidates remain eligible for up to one day. Delivery reserves the posting first. If Telegram acceptance is uncertain the CLI names that posting and holds it for manual inspection; it does not automatically resend. After checking your chat, run `python -m jobfinder.watch --board KIND:SLUG --resolve-accepted IDENT` if the alert arrived. Use `--resolve-unsent IDENT` only if it did not arrive. The next successful poll checks whether a released posting is still live and fresh.
- There is no claim to be the first applicant or subscriber. Employer publishing delays, poll times, outages, partial feeds and delivery latency all affect detection. Closed roles are reconciled on the next successful snapshot. An opening may close between polling and delivery.

Provider references: [Greenhouse Job Board API](https://developers.greenhouse.io/job-board.html), [Lever Postings API](https://github.com/lever/postings-api), [Ashby public posting API](https://developers.ashbyhq.com/docs/public-job-posting-api).
