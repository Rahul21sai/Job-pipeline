# Owner connections

Open **Connections** on the RoleTrail dashboard at [/connections](http://127.0.0.1:8765/connections) to check setup and the latest local receipts. The page and its status endpoint read local settings. The terminal handles the tracker sync and digest operations on this page. Applicant-reviewed mail uses the separate [agent team workflow](agent-team.md). Run the commands from the project directory using the project virtual environment. On Windows, use `.\.venv\Scripts\python.exe` in place of `python` if the environment is inactive.

```shell
python -m jobfinder.connections
python -m jobfinder.connections --preview-notion
python -m jobfinder.connections --preview-whatsapp
```

Previews read the local database and run offline. Use `--db PATH` to preview a separate SQLite snapshot. Notion sync and WhatsApp delivery use the database paired with the current checkout's settings. For a live test, use a separate checkout with its own test database and credentials. Keep previews with private application details in your terminal. Put credentials in the host's private `.env` and restart the dashboard after changing settings. See the [remote access guide](remote-access.md) for using the dashboard away from the host.

## Mirror the application tracker to Notion

Create an internal connection with read, insert and update content capabilities. Add the connection to a private Notion database that you control. Keep the database private because application status and follow-up dates are personal. Copy the **data source ID** by opening the database's **Manage data sources** menu and selecting **Copy data source ID**. [Notion API quickstart](https://developers.notion.com/guides/notion-api/quick-start) · [Retrieving a data source](https://developers.notion.com/reference/retrieve-a-data-source)

| Property | Notion type | RoleTrail value |
| --- | --- | --- |
| Role | Title | Role title |
| RoleTrail ID | Text | Stable ID for the local application |
| Company | Text | Employer |
| Stage | Select | Prepared, Applied, Screen, Interview, Offer, Rejected, Ghosted, Withdrawn |
| Posting | URL | Posting link with recognized requisition query parameters |
| Applied | Date | Recorded application date and time |
| Follow-up | Date | Next follow-up date |

Set `JF_NOTION_TOKEN` to the connection's secret and `JF_NOTION_DATA_SOURCE_ID` to its data source UUID. Run the first command to check access and schema. Set `JF_NOTION_ENABLED=true` before running the second command.

```shell
python -m jobfinder.connections --check-notion
python -m jobfinder.connections --sync-notion
```

RoleTrail assigns stable IDs on the first sync and stores their namespace in the local database. Keep and back up that database to preserve the mirror identity. Each run fetches only the listed properties and creates, updates or skips rows using those IDs. Unchanged rows skip writes. If you seed postings in Notion, add **Review** as an optional Stage and leave their RoleTrail ID blank. An application can adopt one unambiguous Review row with the same canonical posting URL. An archived row, a row with an ambiguous match or a stage changed in Notion is left for the owner to reconcile. The sync returns a nonzero result when it protects rows. [Query a Notion data source](https://developers.notion.com/reference/query-a-data-source)

The mirror sends those seven fields. RoleTrail keeps résumé files, application receipts, email, notes, contact information and activity history locally. Posting URL fragments and unrecognized query parameters are omitted, so a link that needs one of those values should be opened from the local tracker. Additional Notion properties and page content belong to the owner.

After an interrupted creation, RoleTrail looks for the stable ID before retrying. If it cannot find a previously linked page, check the target data source, archive and trash. Restore misplaced pages and their stable IDs to resume. For a truly unacknowledged creation, verify that Notion did not apply the pending write before releasing the reserved ID. Replace the example with the ID in the terminal output.

```shell
python -m jobfinder.connections --release-notion-create 'roletrail:EXAMPLE:23'
```

## Daily WhatsApp summary

Set up a Meta WhatsApp Business Cloud API sender and approve a template for your own opted-in number. This uses the Messages API and a template with four positional body text parameters. Use the text below as the English template body and use example values such as `2026-12-09`, `4`, `2` and `1` during template approval. Select the category that matches Meta's current template policy. [WhatsApp Business Platform](https://developers.facebook.com/documentation/business-messaging/whatsapp/overview) · [Meta template reference](https://developers.facebook.com/docs/graph-api/reference/whats-app-business-account/message_templates/)

```text
RoleTrail update for {{1}}. New saved matches: {{2}}. Saved jobs to review: {{3}}. Follow-ups due: {{4}}. Open your RoleTrail dashboard for details.
```

| Setting | Value |
| --- | --- |
| `JF_WHATSAPP_ENABLED` | `true` to opt in |
| `JF_WHATSAPP_TOKEN` | Private access token with access to send for the configured phone number ID |
| `JF_WHATSAPP_PHONE_NUMBER_ID` | Meta's sender phone number ID |
| `JF_WHATSAPP_OWNER_NUMBER` | Your own recipient number in international E.164 notation, including `+` |
| `JF_WHATSAPP_TEMPLATE` | Approved template name. Default `roletrail_owner_digest` |
| `JF_WHATSAPP_TEMPLATE_LANG` | Approved language code. Default `en_US` |
| `JF_WHATSAPP_GRAPH_VERSION` | Your supported Graph API version. Default `v27.0` |
| `JF_DIGEST_TZ` | Time zone for the daily receipt and follow-up due date. Default `Asia/Kolkata` |

```shell
python -m jobfinder.connections --preview-whatsapp
python -m jobfinder.connections --send-whatsapp
```

The text reports aggregate counts of saved assessments from the preceding 24 hours and follow-ups due on the local date. It reflects saved results on the host. The sole recipient comes from the private owner number setting. A local receipt prevents a second submission on the same local date. Meta acceptance means it acknowledged the request. Check the message in your WhatsApp inbox to verify receipt.

If the request is clearly rejected, fix the setup and run again. If the acknowledgement is missing, pause the scheduled send and check your WhatsApp inbox and provider delivery history. Mark the reservation accepted only when you confirm acceptance. Release it only when you confirm the provider never accepted it. Replace the sample date with the date from the error.

```shell
python -m jobfinder.connections --resolve-whatsapp-accepted 2026-12-09
python -m jobfinder.connections --resolve-whatsapp-unsent 2026-12-09
```

## Schedule on your host

After a preview and a successful manual run, use the same checkout, virtual environment and database in your host scheduler. For WhatsApp, append the send to your working morning command so the message uses the latest saved assessments. Schedule Notion independently so tracker updates can sync even when a job board is unavailable. Keep the host awake at the scheduled time or enable your scheduler's missed-run setting. Omit the commands for channels you have not enabled.

For a UTC Linux host, this example starts the morning workflow at 08:30 in India and uses a separate daily Notion mirror. Replace both absolute paths with private host paths.

```cron
0 3 * * * (cd /absolute/path/to/Job-pipeline && .venv/bin/python -m jobfinder.workbench && .venv/bin/python -m jobfinder.connections --send-whatsapp) >> /absolute/private/path/roletrail-morning.log 2>&1
15 3 * * * (cd /absolute/path/to/Job-pipeline && .venv/bin/python -m jobfinder.connections --sync-notion) >> /absolute/private/path/roletrail-notion.log 2>&1
```

For Windows Task Scheduler, use the same Windows user that runs RoleTrail and set **Start in** to the project directory. Append this PowerShell code to your private morning task and start it once per day.

```powershell
& .\.venv\Scripts\python.exe -m jobfinder.workbench
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& .\.venv\Scripts\python.exe -m jobfinder.connections --send-whatsapp
exit $LASTEXITCODE
```

For the independent Notion task, set the action program to the full path to `.venv\Scripts\python.exe` and its arguments to `-m jobfinder.connections --sync-notion`. See [Workbench](workbench.md) for the existing scan and [Email delivery](email-digest.md) for SMTP setup and scheduling. For Telegram, `python jf.py digest` previews the current digest and `python jf.py daily --send` runs the existing scan and Telegram delivery.
