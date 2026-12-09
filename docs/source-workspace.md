# From a lead to an application

Run [the Windows app](desktop.md) or the existing FastAPI server. Open **Sources** in the same window. No account or API key is required for local files, pasted links or delivery previews.

## Choose the right input

| Where the opportunity started | How to bring it in | What arrives |
| --- | --- | --- |
| WhatsApp | Copy just the public link, select WhatsApp and paste | A lead attributed to WhatsApp. Private chat history stays outside the app. |
| LinkedIn or Indeed | Paste a direct URL, or export an alert and choose Email file | A supported job or post URL. No signed-in session or automated profile scraping. |
| Email on disk | Pick one saved .eml up to 2 MB | Supported direct job links. No subject, sender or original message in the workspace. |
| Gmail | [Configure read access](inbox.md), label selected messages, enter the label and approve the fetch | Direct job links from up to 10 labeled messages. Mailbox permission covers more than the label. |
| Telegram | Forward posts to a dedicated intake bot and approve the fetch | Public links from your own private conversation within up to 100 updates. No arbitrary group history. |
| X | Supply a recent search query and approve the request | Up to 10 posts and their supported public links. The API may use paid quota. |
| Instagram | Give a single hashtag and approve the request | Up to 10 public post links using authorized app access. For a specific reel, paste its public link. |
| Greenhouse, Lever, Ashby, Workday and other configured sources | Review **Job boards**, then use **Scan sources** in Discover | The existing scanner writes captured listings. Endpoints, successful requests and open positions are different measures. |
| Jobs in BLR | Open the saved-page importer from Job boards | A confirmed local import goes to All jobs. Confirm availability on the employer site. |

Review the provider-specific permissions in [inbox setup](inbox.md). Use your private project .env and restart the server. Configured means that local settings passed validation. A successful provider response is a separate check. No provider is contacted by opening the window. Remote API requests are on demand. Do not enter secrets, private email text, or chat histories into the public links box.

## Verify a lead

1. Preview one source, inspect the sanitized destinations, uncheck irrelevant links and save the selection to the research inbox. The preview is kept in server memory for up to 15 minutes. Restarting the server or starting many previews can invalidate it. Preview again if needed.
2. Open **Research inbox**, inspect the original post and find the official job. Choose **Add to All jobs** and confirm the specific employer URL, company, title and work location. Use a Greenhouse, Lever, Ashby, Workday or Amazon Jobs URL with a posting ID. If no supported destination is available, keep the lead for review.
3. Use **View job** to inspect the captured snapshot. Save interesting roles. A reviewed snapshot is evidence of a listing at one point in time. The same vacancy may still appear from a subsequent board scan. Resolve conflicting identities before submitting anything.
4. The Bengaluru preset prioritizes software, backend, applied AI and agentic roles locally or explicitly open to remote work in India. Use **All jobs** to examine worldwide remote, uncertain country, QA and other listings. Existing custom searches remain in effect. An imported-only posting may still need manual preparation until a workbench job exists.
5. Submit on the employer site only after reviewing your résumé. Log the actual submission separately in Applications. An import, bookmark or résumé draft never counts as a submission.

## Owner notifications

Open **Alerts & sync** and select **Preview today's alerts**. WhatsApp uses a rolling count window, email uses unsent results and Telegram uses eligible and review candidates before message length limits. The three totals can differ. Setup and receipts are shown separately. This workspace has no send or sync action.

Use [personal email](email-digest.md), [Telegram and intake](inbox.md), and [WhatsApp and Notion](connections.md) for separate opt-in setup. Only send to an account you control. No integration or recurring task is enabled by the launcher. The separate scheduled ChatGPT shortlist does not have direct access to this computer's database.

## Data flow

```mermaid
flowchart TD
   A["Files and public links"] --> C["In-memory preview"]
   B["Approved API request"] --> C
   C --> D["Selected research links"]
   D --> E["Employer review"]
   E --> F["Local job catalog"]
   G["Board scans and confirmed imports"] --> F
   F --> H["All jobs"]
   F --> I["For you"]
   I --> J["Manual submission log"]
   H --> J
   J --> K["Personal alert previews"]
```

One process serves the UI, import previews and local database. Use a private Windows account and the loopback address. Host processes can access the local service. A shared deployment would need authentication, isolated per-user data and secrets, scoped preview tokens and durable job scheduling. Never expose the local server directly.
