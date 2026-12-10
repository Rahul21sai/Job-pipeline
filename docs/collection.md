# Scheduled collection

The Collection screen lets the owner choose a source, input and polling interval. Enabling a source makes its first check due immediately. The dashboard worker checks for due sources every 30 seconds while the local server runs. Closing a browser tab leaves the server running. Closing the server stops its worker. On restart, a missed schedule runs once. The default interval is six hours. Supported intervals range from 15 minutes to seven days.

| Source | Request for one run | Result |
| --- | --- | --- |
| Employer boards | One ordinary discovery sweep with optional model classification and detail fetches disabled. Shares the dashboard and morning workflow's scan reservation. | Existing catalog and ranking records. The receipt reports distinct postings returned by the sweep and the sweep's new count. |
| Gmail | Up to ten messages from one exact custom label using the read-only account. Each successful page saves the next page token. At the end of the label or after Gmail rejects an expired page token, scanning starts again at the newest page. | Recognized posting and public social links. Message bodies and addresses stay out of the collection ledger. |
| Telegram | Up to 100 pending updates from a dedicated bot. Only private messages from the configured owner contribute links. The next request acknowledges the committed batch using its offset. | Recognized links and eligible forwarded public channel posts. Give this bot a single polling consumer. |
| X | The latest ten posts for one API search query. | Public post permalinks and recognized posting links. Heavy traffic can exceed this window. |
| Instagram | Up to ten recent media records for one hashtag with authorized hashtag search access. | Public Instagram post and reel permalinks. Heavy traffic can exceed this window. |

Social and email items appear in the research inbox for review. Repeated links retain their existing review state. These receipts count recognized links. A successful request can yield zero. LinkedIn and WhatsApp links can also enter through manual intake. Provider access and quotas depend on the owner's account.

## Windows pilot

1. Run the existing setup and open the local dashboard. Start with its fictional pilot data and leave all schedules off. The Collection screen requires no network, credentials or paid keys.
2. To try a live employer sweep later, enable **Employer boards**. Choose each private source individually after setting up that account. The Gmail input is an existing user-created label, the X input is a recent-search query and the Instagram input is one hashtag.
3. Read the last check, next check and recent runs. Pause the source to stop subsequent requests. A request already in progress can finish. Pending private links are discarded if its scope changed during collection. An in-flight employer sweep may finish updating the catalog.
4. Optionally install the per-checkout Windows task to poll every five minutes while signed in, including when the dashboard server is closed. The computer must be awake for collection. This command registers a scheduler only. Individual sources remain under the Collection screen's control.

```powershell
.\tools\install-collector.ps1 -WhatIf
.\tools\install-collector.ps1
.\.venv\Scripts\python.exe -m jobfinder.collection --status
.\.venv\Scripts\python.exe -m jobfinder.collection --due
.\tools\install-collector.ps1 -Remove
```

For another local scheduler, run `python -m jobfinder.collection --due` from this checkout. A foreground service may instead run `python -m jobfinder.collection --worker`. Keep the SQLite database and its lock files on the same local filesystem. The worker and Windows task can coexist. A per-source exclusive SQLite lock prevents them from issuing the same check concurrently. Process exit releases the lock. The next poll marks any unfinished receipt interrupted and retries the still-due schedule. Cursor and research link writes commit together. Changing the credentials resets the Gmail page or Telegram offset before the next request. A change during a private request discards that batch and schedules a fresh check. Identical credentials keep their saved position. Existing unbound cursors start again from the first page. Employer-board writes use the existing replayable sweep. An interrupted employer sweep can keep its shared reservation for up to two hours before another sweep starts.

A partial or failed attempt keeps the last committed private cursor. The worker retries after five minutes initially, doubling the wait to the smaller of the source interval and 320 minutes. A busy shared board sweep defers for five minutes. The database retains the latest 200 receipts plus any active runs. The dashboard returns the 25 most recent. Receipts contain UTC times, counts and a state. A failure carries no provider payload, message or token. Use the individual account check to diagnose access. Credentials stay in the configured local account store or process environment.

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_collection.py tests/test_collection_web.py
```
