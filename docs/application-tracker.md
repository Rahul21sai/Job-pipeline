# Application tracker

Start the local app with `python jf.py serve` and open [the tracker](http://127.0.0.1:8765/tracker). Keep it on the loopback interface. This single-user app has no login. The SQLite database and exported files contain private job search records and may contain your résumé.

## Use a discovered or external opening

1. On **Today** or **All jobs**, choose **Track** next to the posting, then **Track this job**. This reuses the existing record if you already tracked that posting. It makes no model call. Tailoring the job also creates a prepared record.
2. To track a role you found on another platform, choose **Add a job from another platform** and paste its direct posting link. New entries stay in the unsent count.
3. After submitting on the employer's portal, open the record and choose **Record my submission**. Enter the submission time, channel and optional confirmation code. Enter a confirmation code only, without recruiter addresses or message bodies.
4. Confirm that the current prepared PDF is exactly what you used, choose the actual PDF to upload, or select **No copy available**. A local snapshot and SHA-256 fingerprint preserve the selected bytes when the source file changes. The snapshot size limit is 10 MiB. Files prepared outside the configured output folder must be selected explicitly. Older application records display an unknown submission date or unavailable PDF when evidence is missing.
5. Schedule the next follow-up. After you follow up, mark the action complete with its channel. Record a human reply only after receiving one. Update the stage as the application progresses. Closing the application clears pending reminders.

## Outreach before applying

Open a tracked job and select **Log a message you already sent** to record a recruiter email, LinkedIn request, referral request or hiring manager email. You can set a follow-up date before applying. This does not count as an application. For standalone company conversations and templates, use [Outreach and referrals](http://127.0.0.1:8765/outreach).

## Export or audit

**Download Excel** exports Applications and Activity. If the research inbox holds imported openings, the workbook opens on **Review queue** with clickable links, screening notes and editable decisions. Changes made in Excel stay in that file. See [Connections](connections.md) to mirror tracked applications to Notion. When the company outreach log exists, Outreach and Outreach history are separate worksheets. The application sheet contains the application ID, company, role, posting URL, dates, channel, outcome, confirmation reference, local résumé filename, SHA-256 and follow-up date. **Download CSV** exports only application rows in UTF-8 for use with Excel, Sheets or Notion. Download a submitted PDF from its local tracker record.

A saved job or a prepared PDF is counted as sent only when a submission is recorded. Earlier CLI records with an outcome beyond prepared are treated as sent even if the timestamp was never entered. Dashboard times are stored in UTC, while follow-up dates use the local machine's calendar. This view never sends emails, connections or applications. No external account, SMTP settings or model key are needed.
