# RoleTrail V1 on Windows

Start with one private checkout on your own PC. You can import employer listings, search, prepare and approve a one-page PDF, and track applications **without a paid API key, email account, Telegram or cloud hosting**. Internet access is needed to install dependencies and refresh listings. Automated X search is disabled in V1. Paste individual public links in Sources if needed.

## Install the rahul branch

Install Git and Python 3.13 with `python` on PATH. In PowerShell, choose a short, writable directory outside shared or synced folders. Use a new folder for branch testing. Your existing checkout and its application history stay separate.

```powershell
git clone --branch rahul https://github.com/Rahul21sai/Job-pipeline.git RoleTrail-V1
Set-Location .\RoleTrail-V1
git branch --show-current
python --version
.\setup.ps1
& '.\Start RoleTrail.cmd'
```

Expect `rahul`. Setup creates a virtual environment, installs dependencies, copies the settings template if needed and runs tests. The setup messages about TeX and model keys concern optional tailoring. Résumé Studio works without them.

If Windows blocks the PowerShell script, open **Start RoleTrail.cmd** directly and accept the dependency prompt. This skips the setup test run. Before configuring optional accounts, create the settings file if absent.

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Leave the launcher open. Use the address it prints, usually [127.0.0.1:8765](http://127.0.0.1:8765). Use that same port for the paths below. Keep this single-user service on loopback because local access has no login. Run subsequent commands from the same checkout in a second PowerShell window. See [Windows troubleshooting](desktop.md) if launch fails.

## Try one job before connecting accounts

1. Open **Search preferences** (`/profile`). Use one entry per line for roles, places and skills. For example, try **Backend Engineer** and **Software Engineer**, with **Bengaluru** and **Remote** on separate lines for city jobs and remote roles explicitly open in India. Enter your real professional start date. If that field is locked, check `JF_EXPERIENCE_START` in your environment. Choose **Save preferences**. Use **Recheck saved jobs** after changing preferences.
2. Open **Jobs** (`/jobs`). In an empty workspace, clear searches and filters, then choose **Import existing jobs**. This checks HackerRank, Observe.AI, Groww, G2 and Paytm once. It saves available results without sending alerts or applications. Review any boards that failed. A partial result leaves gaps in coverage.
3. Look in **For you** first. Try **All jobs**, search for `backend` or a company name, then narrow by location, experience or work mode in **Filters**. If results are empty, clear filters. Open **Details**, check the original listing, seniority, location and work authorization, then **Save job**. Refresh the page and confirm the bookmark persists.
4. Choose **Prepare résumé**. Paste verified plain text with your name first, titles and dates on separate lines, and achievements starting with `- `. Check the full employer description and supply missing text. Choose **Prepare draft**, review the selected bullets, **Save edits** if needed, verify each claim and **Approve this version**. Download and inspect the exact PDF. Approval alone sends nothing. See [Résumé Studio](resume-workspace.md) for layout errors and version history.
5. After a confirmed submission, check **Applications** (`/tracker`) for the existing record. For a manual application, use **Record my submission** with the time, channel, optional confirmation code and actual PDF. Set a follow-up date. [Tracker instructions](application-tracker.md) cover replies and stage changes. If an attempt has an unknown result, check the portal or sender records before retrying.

**For a rehearsal**, stop after reviewing the PDF. Keep live submission, SMTP and alerts off. On later mornings, refresh your configured sources with **Scan sources** or review the running monitor, shortlist a few suitable jobs and check due follow-ups.

## Work with the agent team

Open **Work on this job** or select the vacancy in **Agent team** (`/agent`). **Delegate next task** runs one specialist. **Run review cycle** checks due sources, then runs at most one vacancy step before returning control. Check its result before continuing.

| Task | What to do |
| --- | --- |
| Job boards and Social research | Enable only wanted sources in `/collection`. Check coverage and verify each lead against the original employer posting. |
| ATS résumé and Applications | Review the draft, approved version and destination. Choose the employer's supported application channel. |
| Screening answers | With the latest résumé approved, choose **Find an example**, enter a technical question and choose **Draft answer**. Check the cited bullet before **Copy excerpt**. Answer personal and eligibility questions yourself. |
| Follow-up planner | After a confirmed submission, review the suggested next step and set your own reminder in Applications. |
| Cold email and LinkedIn connections | Choose a real contact and review the note. Optionally select your own LinkedIn `Connections.csv` in Outreach. Send LinkedIn messages yourself in LinkedIn. |

See [the eight specialists](agent-team.md) for the inputs each one uses.

## Submit one approved Lever application

Contact autofill is the default. One-time submission is an optional, local pilot for simple, single-step Lever applications. It needs neither an employer API key nor an SMTP account. Use it only where the employer permits assistance.

1. In Chrome or Edge, open the local **Autofill** page. Extract the ZIP under **Install the Chrome or Edge extension** or use `tools/apply-assist/extension` in this checkout. On the browser's extensions page, enable **Developer mode**, choose **Load unpacked**, select the folder containing `manifest.json` and pin the extension. Reload it after updates.
2. Save the contact fields you want to reuse. Open **Autofill** from a supported job and download the approved PDF. The posting needs verified eligibility, a current profile match and an employer observation less than 24 hours old.
3. Check **Enable one submission** for this vacancy and click **Prepare autofill**. Keep this tab open. The packet expires after ten minutes. **Cancel preparation** revokes an unused packet.
4. Open the extension on the RoleTrail tab. Choose **Use prepared application** and **Open employer application**. Reopen the extension on the employer tab. Preview the form, select fields and choose **Fill reviewed fields**. Attach the exact approved PDF. Complete any remaining answers and consent choices yourself.
5. Choose **Review completed form**. Verify the employer, URL, answers and attachment. **Stop here during a rehearsal.** On a compatible form the approval checkbox and **Submit application once** authorize one real attempt. Edits require another review.
6. Check for employer confirmation. Return to **Autofill**, or open **Applications → Check submission in Autofill**. Select the verified result, optionally add a reference, then choose **Record result**. Confirmation records the PDF and application time. If you are unsure, leave the attempt pending. Retries remain blocked until you verify the result.

The browser test intercepted one compatible native submission. The live Lever form inspected used a scripted button and hCaptcha, so it required manual submission. Compatibility with a live accepting employer remains unverified. For other portals, custom layouts, sign-in and verification challenges, finish on the employer site and record the result in Applications. See the [extension guide](../tools/apply-assist/README.md).

## Optional accounts and costs

Configure only what you use. Keep tokens and personal files out of Git, chat, screenshots and command history. Edit the private `.env` in the project root or use [Account settings](connector-setup.md) (`/settings/connections`) for supported accounts. Use one place per account. Locally saved settings take precedence over the file. **Forget saved settings** removes a saved account and reactivates any settings still in the environment. Restart the dashboard and any workers after changing settings.

| Optional feature | What you need |
| --- | --- |
| Model ranking for screening answers | Set `JF_PROVIDER` and the corresponding key, e.g. `openai` with `OPENAI_API_KEY`, `anthropic` with `ANTHROPIC_API_KEY`, or `groq` with `GROQ_API_KEY`. Leave ranking off to match locally. Opting in for one question can send the question and up to five matching bullets to the provider and incur usage charges. |
| Gmail job intake | Enable the Gmail API in your Google Cloud project. In Account settings enter your Desktop OAuth client ID and secret, then select **Continue to Google**. Review the read-only mailbox grant. In `/collection`, enable the schedule for one dedicated Gmail label. The label limits collection queries while the grant allows broader mailbox reads. This connection is independent of SMTP. |
| Telegram job intake | A dedicated inbox bot with `JOBFINDER_TELEGRAM_INTAKE_TOKEN` and your numeric `JOBFINDER_TELEGRAM_OWNER_ID`. Keep this separate from the notification bot below. |

Mail providers, model use and hosted infrastructure can carry their own charges. Use the local workflow to avoid paid scraping and cloud dependencies.

## Optional priority monitor and Telegram alerts

Run a single check first. Preview saves results locally. The first complete check establishes a silent baseline, so use the Jobs import for existing openings.

```powershell
.\.venv\Scripts\python.exe -m jobfinder.monitor run --once --preview
.\.venv\Scripts\python.exe -m jobfinder.monitor status
```

Open **Priority monitor** (`/monitor`) and check each board's last success. By default HackerRank, Observe.AI and G2 are scheduled every minute, Groww and Paytm every three minutes. Network failures and rate limits can delay checks. Optional background résumé drafts use a separate UTF-8 file, `private/priority-master.txt`. Keep it in sync with your verified master. Drafts still require review.

For continuous local checks without Telegram, run `.\.venv\Scripts\python.exe -m jobfinder.monitor run --preview`. For phone alerts, stop that process and follow these steps.

1. Create a dedicated private delivery bot through [BotFather](https://t.me/BotFather). Start a private chat with your bot and put its token in `TELEGRAM_BOT_TOKEN`.
2. Run `.\.venv\Scripts\python.exe -m jobfinder.monitor chat-id`. Send the displayed phrase privately to your bot, press Enter and save the returned number in `TELEGRAM_CHAT_ID`.
3. Verify the mode, optionally send **one real test alert to yourself**, then start the continuous worker.

```powershell
.\.venv\Scripts\python.exe -m jobfinder.monitor check
.\.venv\Scripts\python.exe -m jobfinder.monitor test-alert
.\.venv\Scripts\python.exe -m jobfinder.monitor run
```

Default delivery switches to Telegram when credentials are ready. To keep alerts off, use `--preview` or set `"delivery": "preview"` in `private/monitor.json` while preserving any other settings. The PC must stay awake. Use [Windows scheduling](monitor-hosting.md) only if you want automatic starts.

## Optional email

Use one personal account that permits authenticated SMTP. For Gmail or Microsoft 365, open **Account settings → Email owner digest**, select the provider, enter your sender address, login email and provider-supported SMTP password or app password. **Run read-only check** tests authentication without sending mail. Leave the two sending switches in `.env` off to start.

Alternatively, use the following template in `.env`. Replace the examples with the sender's authorized address and your provider's SMTP settings.

```dotenv
JF_OWNER_EMAIL=your-address@example.com
JF_SMTP_HOST=smtp.example.com
JF_SMTP_PORT=465
JF_SMTP_TLS=implicit
JF_SMTP_USER=your-address@example.com
JF_SMTP_PASSWORD=replace-with-provider-credential
JF_DIGEST_TZ=Asia/Kolkata
JF_APPLICATION_SMTP_ENABLED=false
JF_OUTREACH_SMTP_ENABLED=false
```

**Personal Gmail example.** If your account allows [app passwords](https://support.google.com/accounts/answer/185833), turn on 2-Step Verification, generate an app password specifically for RoleTrail, and store that value privately in `JF_SMTP_PASSWORD`. Use your full Gmail address for both owner and username, `smtp.gmail.com` as the [SMTP server](https://support.google.com/a/answer/176600), port `465` and `implicit`. Keep your regular Google password out of the app. If the option is unavailable, use an approved SMTP provider or compose manually.

If the provider requires STARTTLS, use `JF_SMTP_TLS=starttls` and its port, usually `587`. Keep the two external-send switches off while testing your own inbox.

### Personal digest

Refresh configured public sources without model classification and preview the saved matches. The preview needs no SMTP details.

```powershell
.\.venv\Scripts\python.exe jf.py daily --no-classify
.\.venv\Scripts\python.exe -m jobfinder.mail_digest --dry-run
```

Check the scan outcome. When ready, run `.\.venv\Scripts\python.exe -m jobfinder.mail_digest --send` to email **only your owner mailbox**. Check the inbox or spam folder. The digest guards against repeat sends on the same local date. `jf.py daily --send` uses Telegram. See [digest scheduling and delivery recovery](email-digest.md).

### Application email to the employer

Set `JF_APPLICATION_SMTP_ENABLED=true` and restart. In the job's **Autofill** view, **Apply by email** appears only for supported employer instructions or a prior receipt. Use **Preview email and résumé**. Inspect the exact sender, employer address, subject, message and attached PDF. Check the confirmation and choose **Send this application** only when ready. If the option is missing, follow the original posting's instructions.

For optional queued delivery, open **Approvals** (`/approvals`), select **Level 4 settings**, set a daily cap and enable it. For each eligible job choose **Review email** and **Authorize email** after checking the full packet. Authorization lasts 24 hours. Replace the ordinary monitor with a single continuous worker.

```powershell
.\.venv\Scripts\python.exe -m jobfinder.monitor run --with-applications
```

The worker can send immediately once authorized. Each attempt counts toward the UTC-day cap. **Stop Level 4** cancels queued authorizations. A reserved delivery may still complete. SMTP acceptance records the provider's acceptance. Track any human reply separately.

### Recruiter outreach

In **Outreach** (`/outreach`), prepare a message with a named recipient and concrete work example. Review it and choose **Compose in email app** for manual sending. To send from RoleTrail, enable only the extra switch `JF_OUTREACH_SMTP_ENABLED=true`, restart, then use **Preview SMTP email** and **Send this email via SMTP**. Keep outreach separate from application records. For an uncertain result on any mail channel, check provider records before attempting another send.

## Stop, back up and recover

1. Turn off unwanted collection schedules in `/collection`. Stop Level 4, reset both SMTP switches to `false` and disable any scheduled digest task. Remove unused credentials where you configured them. If installed, pause the Windows monitor task with `.\tools\install-monitor.ps1 -Stop`.
2. Press **Ctrl+C** in each running dashboard and monitor terminal. Closing a browser tab leaves the server running.
3. From the checkout, run the backup command after you've created local data.

```powershell
.\.venv\Scripts\python.exe -m jobfinder.backup create
```

The command saves and verifies a timestamped folder under `$HOME\RoleTrail-backups`. Protect it as personal data. It includes local databases and private workspace files. Keep `.env`, saved account credentials, the encryption key for saved application answers and any external files separately. A Git branch backup covers code only.

To verify or restore, substitute the printed backup path and use a new, empty destination. Restore sets Telegram alerts to preview.

```powershell
.\.venv\Scripts\python.exe -m jobfinder.backup verify "C:\path\to\roletrail-backup"
.\.venv\Scripts\python.exe -m jobfinder.backup restore "C:\path\to\roletrail-backup" --into "C:\RoleTrail-Recovery"
```

## Hosting limits

The [Vercel setup](vercel-hosting.md) requires private deployment protection, dedicated Turso storage, private Blob storage and secrets. It uses a separate database. The repository schedules one daily collection at 07:00 IST for HackerRank, Observe.AI and G2, with a 300-second function ceiling. Use the local checkout for the starter import, extension, application email worker and continuous monitoring.
