# RoleTrail operating guide

## The daily workflow

Start with **Preferences** for SDE, backend, platform and AI engineering roles. Use **All jobs** for broad discovery and **For you** for the personal shortlist. Compare location, work eligibility, required experience and employer evidence before applying. Save a filtered view for each recurring search. Saved layouts and appearance are browser preferences.

Use **Live monitor → Edit coverage** for the direct-board list. The initial five targets use one- or three-minute intervals. Select **Bengaluru tech** for a broader local feed across levels. This changes the monitoring scope, so keep a personal saved view for the roles you actually want. A city match is a lead. A listing that says only “India” can be missed. Save changes and restart the worker. Check the latest successful check per employer and reopen the official posting before applying.

## What is running?

Opening a dashboard starts the local web application. It can run the existing enabled collection schedules. The priority worker is separate. Opening a screen, saving coverage or seeing a fresh page timestamp does not start that worker. For continuous operation use one approved always-on machine with the same database, private configuration and job history. The [no-Docker instructions](monitor-no-docker.md) cover Windows and a private Linux user service. Leave it in preview while validating coverage. The browser-hosted deployment and a local SQLite install have different stores.

| Input | How to activate it | Actual coverage |
| --- | --- | --- |
| Public employer boards | Choose from 93 configured board IDs. Public feeds need no personal login. | Direct Greenhouse, Lever and Ashby adapters. Five are selected initially. A one-minute interval is a target where permitted. |
| Additional career pages | Configure reviewed public pages using the [crawler guide](crawl-pages.md). | Optional static checks have a 15-minute minimum. The watcher does not cover every careers site. |
| Gmail | Connect a personal account with its supported OAuth flow and enable only the target label. | Scheduled label intake and existing workspace records. No company Outlook access is assumed. |
| X | Paste a public link in Sources. | Automated search is planned for V2. |
| Instagram | Configure an authorized Meta account, token and hashtags. | Hashtag discovery depends on the permissions of the connected account. |
| Telegram | Set up the owner bot and allowed chat for intake. Configure the alert destination separately. | Forward posts to the configured bot. No arbitrary private channel reading. |
| LinkedIn and WhatsApp | Paste supported public post or job links into the Inbox preview. | Select the intended links and save them for review. No automated access to private groups, sessions or direct messages. |

Enabled social and email schedules have a 15-minute minimum. Direct-board polling, optional social collection and web-view refresh are independent. The worker records material changes from complete snapshots. Two complete misses are required before reporting that a posting disappeared. A relisting can be recorded later. Rate limits, source failures and an employer's publication delay can extend the actual detection time.

## Prepare and apply

1. Open the job drawer. Confirm the employer link, eligibility reasons and timestamps. A startup or enterprise filter relies on reviewed company data and can be incomplete.
2. Save truthful master résumé evidence. In **Résumé studio**, inspect the matching lines and the exported text. Supported keywords must occur in the job description, the draft and the extracted PDF body. The metadata describes visible content. No ranking or shortlist outcome is guaranteed. Keep the current single-page PDF and glyph limits in mind.
3. **Level 3** is the default. Review each role, draft and portal handoff. Complete employer screening and consent on the employer page. The optional extension assists supported forms. Record a real submission separately.
4. **Level 4** works only for eligible employer-directed email applications in the local owner workspace. Set up your personal sending account and SMTP credentials privately, then choose the daily cap in **Approvals**. Each authorization covers one exact sender, verified recipient, job, message and approved PDF. It expires after 24 hours. Only a continuous monitor explicitly started with `--with-applications` can process this queue. A stop cancels queued items. It cannot withdraw a delivery already reserved or sent. A matching confirmed change in the local monitor since the listing was checked or the packet was authorized blocks the send. Refresh the employer listing and review it again. This check only covers recorded events on the matching primary provider board. It cannot detect a change the monitor has yet to observe. An uncertain SMTP result requires manual reconciliation. No bulk unattended portal application is enabled.
5. In **Applications**, record the source and employer URLs, submitted version and outcome. Opt in to retaining relevant answers from manual entry or selected Autofill fields. Review the answers for accuracy and keep credentials, identity numbers and sensitive questions out. Follow the [tracker guide](application-tracker.md) for storage and removal. RoleTrail cannot infer edits made on another website.
6. Use **Inbox** for recorded responses, interview events, due follow-ups and failures. **Relationships** keeps private notes by recruiter and employer. Use Ctrl+K or ⌘K to return to the relevant job, application or contact.

## Access and rollout

The local application and public-board preview need no account keys. Set connection values in **More tools → Account setup** or private configuration on the approved host. Keep secrets, tokens, session cookies, passwords and corporate credentials out of chat and source control. Real alerts require the alert provider configuration. Local browser use requires Python and permitted package downloads. A browser frontend alone cannot provide continuous background work.

The release uses additive tables. Back up the existing database and its matching key material before an upgrade. A separate install starts with separate data. Do not run two monitors against the same account, publish local ports, point a test at a production database or move private data between devices without permission.
