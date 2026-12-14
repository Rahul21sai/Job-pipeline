# Monitor RoleTrail without Docker

The browser shows the history stored on the machine that runs the worker. A sleeping laptop cannot monitor jobs. A separately hosted browser deployment has its own data and schedule. Keep the worker, dashboard and private files on one persistent machine for a shared history. Choose a personal host that permits this workload. Never expose the local dashboard or SQLite files publicly.

## Configure the sources from your browser

Open **Priority monitor → Edit coverage** on the local dashboard. Save your choices, then restart the worker. This writes `private/monitor.json` and preserves any separate `private/crawl-pages.json`. Editing coverage never starts collection or sends messages. If someone changed the settings in another tab, reopen coverage.

- **Saved profile** uses the early-career title rules from your search preferences. **Bengaluru tech** checks technical titles at all levels where the board lists Bengaluru, Bangalore or BLR. A role labeled only “India” can be missed. This is a discovery filter. Check the actual requirements separately.
- Search by company or board ID. Newly selected boards default to 15 minutes. **Add visible boards** selects only the filtered results and keeps existing intervals. Priority direct feeds accept 1–1,440 minutes. Reserve one-minute checks for a small number of employers that permit them. Approved [static career pages](crawl-pages.md) keep their separate 15-minute minimum. Same-provider serialization, slow responses, failures and cooldowns can increase delays.
- **Preview only** records events locally. **Telegram if configured** sends alerts if valid settings exist. **Require Telegram** stops startup when those settings are missing. Set the bot token and private chat ID on the worker host, following [worker setup](monitor-hosting.md). Keep secrets out of chat, commands, service definitions and logs.
- **Save matches and prepare drafts** uses the existing local Studio flow. A verified master file and a complete posting are required for a draft. This option does not authorize sending.
- **Send changes** is off by default. It sends material updates only for jobs already marked sent. Changing scope drops pending alerts that fall outside the new scope on selected boards. Switching from preview to Telegram may deliver eligible new matches from the last 24 hours. Earlier local changes remain local.

## Run on an awake Windows computer

After normal project setup, open PowerShell in the directory containing `jf.py`. Inspect the configuration offline, then start a continuous preview.

```powershell
.\.venv\Scripts\python.exe -m jobfinder.monitor check
.\.venv\Scripts\python.exe -m jobfinder.monitor run --preview
```

Watch **Last successful check** for each source. A heartbeat only confirms the process is alive. **Feed freshness** groups boards by the age of the most recent successful check. A board is late after two configured intervals. A failure can coexist with a recent success. The summary does not change retry times or dispatch rules. When timestamps allow, recent matches show the delay from reported publication to detection and from detection to recorded confirmation. Manual reconciliation can extend the latter. Stop with Ctrl+C. For real alerts, configure the private chat, select the delivery mode and restart without `--preview`. The [Windows sign-in task](monitor-hosting.md#windows-at-sign-in) is optional where local policy permits it. Neither launcher needs Docker.

## Keep running on a private Linux host

Use a persistent host with Python 3.13, systemd user services and access to the public sources you chose. The supplied user unit assumes this checkout is in `~/RoleTrail`. Work as the unprivileged user who owns it. Adjust both paths in the copied unit if your directory differs.

```sh
cd "$HOME/RoleTrail"
umask 077
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m jobfinder.monitor check --preview
mkdir -p "$HOME/.config/systemd/user"
cp -i tools/roletrail-monitor.service "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable --now roletrail-monitor.service
systemctl --user status roletrail-monitor.service
.venv/bin/python -m jobfinder.monitor status
```

For approved static pages, install `requirements-crawler.txt` in the same environment before starting. The provided unit runs in preview. It opens no listening port. Verify the worker survives logout and reboot before relying on it. Check `loginctl show-user "$USER" -p Linger`. A host administrator can enable lingering for your account if needed and permitted. A provider that suspends idle instances will interrupt checks.

After confirming coverage and the intended recipient, remove `--preview` on the copied unit’s `ExecStart` line to allow configured Telegram delivery. Run `systemctl --user daemon-reload` and `systemctl --user restart roletrail-monitor.service` after unit edits. Restart alone is sufficient after coverage edits. Review failures with `journalctl --user -u roletrail-monitor.service -n 50`. Stop and disable this installation with `systemctl --user disable --now roletrail-monitor.service`. Run only one active alert sender.

## Keep running on a Mac

Use a checkout outside Documents, Desktop, Downloads and iCloud Drive, for example `~/RoleTrail`. macOS asks before a background service can read those folders, and the service waits silently until someone clicks **Allow**. Create `.venv` in that checkout, then run:

```sh
tools/install-monitor.sh install      # Preview only. Starts now and at each sign-in.
tools/install-monitor.sh status
tools/install-monitor.sh uninstall    # Keeps job history and settings.
```

The installer confirms a heartbeat. If none arrives in 60 seconds, it removes the service and reports the likely cause. macOS restarts the worker about a minute after a crash. A closed or sleeping Mac checks nothing. After confirming coverage and one test alert, use `install --live` to allow the delivery mode saved in `private/monitor.json`. Run only one active alert sender.

## Get a warning when the computer goes offline

A stopped computer cannot report its own failure. Use a check-in service that warns you when signals stop, for example [Healthchecks.io](https://healthchecks.io).

1. Create one check. Set the period to 5 minutes and the grace time to at least 15 minutes. Send its warnings somewhere other than the job alert chat.
2. Put its private address in `.env` as `JF_OUTAGE_URL=https://...`. Treat it like a password.
3. Run `python -m jobfinder.monitor test-outage`, then restart the monitor.
4. Stop the monitor once and confirm that the warning reaches you.

The monitor signals every 5 minutes, in preview too. It stays silent when more than half of the boards have no recent success, so a lost network also raises the warning. A board counts as recent for 10 minutes or two intervals, whichever is longer. The request has no job or personal data. The service sees your network address and the time. A laptop that sleeps will raise a warning each time.

## Back up and restore

Stop the monitor and close the dashboard first. The command refuses to run beside the monitor. It cannot detect an open dashboard.

```sh
python -m jobfinder.backup create                          # Saves to ~/RoleTrail-backups.
python -m jobfinder.backup verify BACKUP_FOLDER
python -m jobfinder.backup restore BACKUP_FOLDER --into NEW_CHECKOUT
```

Restore refuses a folder that already has private data. It prepares everything first, switches Telegram to preview and undoes a failed attempt. Backups hold your databases, résumés, job descriptions, referrals and settings without encryption, so keep them on an encrypted disk. They leave out `.env`, saved account logins and the key for encrypted application answers. Keep those separately.

## Optional background work

These flags require a continuous run. The CLI rejects both with `--once` or `--preview`. Add only the work you intend to run.

| Flag | What it does |
| --- | --- |
| `--with-collection` | Checks once per minute for enabled, due Gmail label, owner-forwarded Telegram, X and Instagram schedules. Their configured interval stays at least 15 minutes. The source lock and cursor are shared with the dashboard. |
| `--with-applications` | Checks at most once per minute for one locally authorized application in the approval queue. This can send a real email. The approval policy, item authorization and delivery safeguards still apply. |

The **Delivery** dropdown controls Telegram alerts only. Explicitly enabling the application worker can send authorized email even without Telegram. Neither optional worker starts from the included service template. Configuring a social account alone does not enable its schedule. LinkedIn and WhatsApp rely on owner-provided eligible links through **Import social links**, email or owner-forwarded messages. RoleTrail has no direct access to private groups or unrestricted timelines. Social leads are for review and do not enter the priority alert queue automatically.

## Understand posting changes

The first complete snapshot and checks after a long outage establish a silent baseline. New targeted IDs use the existing publication and freshness checks. Recent matches shows first detection separately from employer publication. The change log compares titles, location, deadlines and canonical links. When the provider supplies text, the worker also compares normalized description hashes, even when Studio capture is off. The first available text establishes a reference. Missing text keeps the last hash. The change log stores hashes, not the full description. Cosmetic changes to letter case, whitespace and known tracking parameters are ignored for stable IDs.

Each removal event requires two complete checks missing the same ID. Failed checks retain the last complete snapshot. An absent listing is evidence that the board stopped showing it. After two such checks, a saved job leaves **For you** and is marked **No longer listed** in **All jobs** until it appears again. Only the employer can confirm the job is closed. A passed deadline and a subsequent relisting are separate events. The worker prioritizes new matches over changes, coalesces pending changes for a job, spaces accepted updates for the same job by at least five minutes and shares Telegram cooldowns across the queue.

If Telegram does not acknowledge a send, automatic retries stop for that item. Check your private chat before resolving it. Stop the worker, run `python -m jobfinder.monitor uncertain`, then use `python -m jobfinder.monitor resolve-change 42 accepted` for a confirmed change, replacing 42 with its event ID. Use `dismiss` to close the record without a retry. Original posting alerts use the separate `resolve` command in [worker setup](monitor-hosting.md). Restart the worker after review.
