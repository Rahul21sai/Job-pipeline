# Daily personal email

The email contains new saved matches and jobs that need your review. Each group separates markets such as India and US-restricted remote. The message includes the company, title, location, available posting link and first-seen time. It lists an employer posting date only when the source provides one. This is a personal digest addressed to the mailbox you configure. It does not upload a résumé, include contact lists, reach out to a recruiter or change an application.

## Preview

Run these commands from the project directory with the project virtual environment active.

```shell
python jf.py daily --no-classify
python -m jobfinder.mail_digest --dry-run
```

The first command gathers public listings and runs the existing eligibility checks. With `--no-classify` it does not call a model. The second command reads the saved database and prints the email to your terminal. It needs no SMTP configuration and leaves the database unchanged. Use `--db PATH` to preview a separate SQLite snapshot. An empty result describes only the saved assessments. Check the discovery log to see whether all your sources responded.

## Enable delivery to yourself

Set these values in your private project `.env` on the machine that runs discovery. Use your mail provider's supported SMTP credentials. Keep passwords out of terminal history, issue descriptions and Git. The same owner address is used for the From and To headers and the SMTP envelope. There is no CC, BCC or per-job recipient.

| Setting | Purpose |
| --- | --- |
| `JF_OWNER_EMAIL` | Your personal mailbox, as a single plain address |
| `JF_SMTP_HOST` | Your mail provider's authenticated SMTP hostname |
| `JF_SMTP_PASSWORD` | Provider-issued SMTP credential stored locally |
| `JF_SMTP_USER` | Login name if different from your owner address |
| `JF_SMTP_TLS` | `implicit` (default) or `starttls`. Both verify the TLS certificate before authenticating |
| `JF_SMTP_PORT` | Optional. Defaults to 465 for implicit TLS and 587 for STARTTLS |
| `JF_DIGEST_TZ` | Optional. Defaults to `Asia/Kolkata`. UTC also works without an IANA time-zone database |

```shell
python -m jobfinder.mail_digest --send
```

Email delivery uses the database paired with the current checkout's settings. To test live delivery from a separate database, run from a separate checkout with its own test database and credentials. An acceptance message means the SMTP server accepted the email. Check the owner's inbox or spam folder for receipt. Missing settings, connection refusals and an unresolved delivery produce a nonzero exit. No other channel is required. The Telegram delivery cursor is independent.

## Schedule one daily run

For **08:30 India time**, schedule a single task on a machine with a persistent copy of the production job database. The task starts the scan at that time and sends after it finishes. It cannot promise the first notification after a company publishes a role. Polling delay, board indexing and scan duration all affect that time.

On Windows, save the following as a private `morning.ps1` and update the checkout path. In Task Scheduler, set a daily trigger for 08:30 on a machine using India time, use the existing Windows user account, and run `powershell.exe -NoProfile -File "C:\path\to\morning.ps1"`. If a task already runs `jf.py daily`, append the mail command to that task so discovery runs once.

```powershell
$ErrorActionPreference = "Stop"
Set-Location "C:\path\to\Job-finder"
& .\.venv\Scripts\python.exe jf.py daily --no-classify
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& .\.venv\Scripts\python.exe -m jobfinder.mail_digest --send
exit $LASTEXITCODE
```

On a Linux host whose scheduler runs in **UTC**, 03:00 UTC is 08:30 India time. Replace both the checkout and logging paths with private absolute paths. Keep the machine awake and back up the database. The digest reads the same database `jf.py` uses. Do not put SMTP credentials or the database in a public Actions artifact.

```cron
0 3 * * * (cd /absolute/path/to/Job-finder && .venv/bin/python jf.py daily --no-classify && .venv/bin/python -m jobfinder.mail_digest --send) >> /absolute/private/path/job-finder-morning.log 2>&1
```

## Delivery history and recovery

The first successful digest considers assessments from the preceding 24 hours. Later digests catch up on newly assessed jobs, including changes from review to matched. A repeated scan with the same stored decision does not repeat the alert. A reservation in the job database prevents overlapping runs and repeat sends on the same local date. New assessments made later that day appear in the next digest. `owner_digest` records dates and delivery state. `owner_digest_items` records the job IDs, decisions and assessment times included. Neither table stores the owner's email, access credentials or full message contents.

If SMTP explicitly rejects delivery, fix the configuration and repeat `--send`. If a process stops mid-send or the SMTP acknowledgement is lost, the next run reports an unresolved date. SMTP cannot guarantee exactly-once delivery across this failure. Stop the scheduled task and confirm that any running digest process has exited before investigating. Check the mailbox and provider delivery log before resolving. If the provider accepted the message, run the first command below. If you have confirmed the provider did not accept it, run the second. Replace the sample date with the one in the error. Neither command sends an email. Resume the schedule afterward.

```shell
python -m jobfinder.mail_digest --resolve-accepted 2026-12-09
python -m jobfinder.mail_digest --resolve-unsent 2026-12-09
```
