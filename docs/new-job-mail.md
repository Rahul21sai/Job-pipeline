# Daily job alerts for the owner

The local Windows collector can send one daily email and one Telegram summary
of newly discovered eligible jobs. Both start **disabled**. Each channel has its
own enrollment and receipts. A missing email account or a lost SMTP response
does not prevent Telegram delivery. The priority monitor stays in preview mode.

## Preview without sending

Run these commands from the V1 checkout. The first prints a fictional inbox
example without opening the database or loading private settings. The other
two read local results without contacting a provider or changing receipts.

```powershell
.\.venv\Scripts\python.exe -m jobfinder.new_job_mail --test-preview
.\.venv\Scripts\python.exe -m jobfinder.new_job_mail --dry-run
.\.venv\Scripts\python.exe -m jobfinder.new_job_mail --telegram-preview
```

Before enrollment, a catalog preview shows examples from the past 24 hours.
Later previews show that channel's unsent candidates. A preview cannot verify
inbox delivery. This CLI has no send command.

## Enable a daily summary

1. Configure and verify the desired owner accounts in [Connections](connector-setup.md).
   Use a personal SMTP account and owner mailbox for email. Use a dedicated bot
   and the owner's private chat for Telegram. The collector requires a successful
   verification receipt for each current account. Changing the account requires
   another check. A custom SMTP server without a supported check stays held.
2. In this checkout's private environment, set only the channel flags you want.
   The example below shows both enabled. Set the hour from 0 to 23 in the local
   Windows time zone. The default is 9 AM, which is 09:00 IST on a PC set to India.
3. Restart the local session to reload its private settings. To pause a channel,
   set its flag to `false` and restart the session.

```dotenv
JF_NEW_JOB_EMAIL_ENABLED=true
JF_NEW_JOB_TELEGRAM_ENABLED=true
JF_NEW_JOB_DIGEST_HOUR=9
```

The first enabled check skips all jobs already in the catalog. The first
daily check at or after the chosen hour groups active, eligible matches that
arrived after enrollment. If the PC sleeps through that time, the next check
after the hour catches up. Jobs remain eligible across missed days while they
are active. No empty digest is sent. Jobs arriving after the daily check wait
until the next scheduled day.

The sender excludes missing listings, previous submissions and previously
alerted vacancies. First seen is the discovery time, which can differ from
the employer's posting date. The Telegram summary includes the total and as
many complete entries as fit. Its local catalog link opens on the RoleTrail PC.
Only the reviewed account determines the destination. These settings grant
no application or outreach permission.

The older [daily email workflow](email-digest.md) has separate receipts and
also includes review items and follow-ups. If both workflows are enabled,
the two emails can include the same job.

## Investigate a delivery

| Collector result | Meaning |
| --- | --- |
| `disabled` | Neither channel is enabled or the runtime is hosted. |
| `enrolled` | The existing catalog was skipped. |
| `empty` | No new eligible jobs at today's check. |
| `waiting` | Before the scheduled hour, already checked, in provider cooldown, or catalog changed during assembly. |
| `unverified` | Verify the current account before allowing a send. |
| `accepted N` | The provider acknowledged one summary covering N jobs. Check the inbox or chat to confirm receipt. |
| `refused` | Definite failure. The worker waits at least an hour and respects longer provider cooldowns. |
| `unavailable` | Check local storage, the hour setting, and account setup. |
| `held BATCH` | Delivery is in progress or unconfirmed. That channel pauses until the outcome is known. |

If a batch stays held, pause the collector and check the inbox or chat and
provider history. After **confirming acceptance**, run
`python -m jobfinder.new_job_mail --resolve-accepted BATCH` in V1's virtual
environment. Only after **confirming non-delivery**, use
`--resolve-unsent BATCH` instead. Replace `BATCH` with the reservation ID from
the corresponding preview. Neither command sends messages. Leave an uncertain
batch held.
