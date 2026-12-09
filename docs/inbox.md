# Bring selected inbox leads into RoleTrail

Run these commands from the checkout with its virtual environment activated. Each command previews by default. Add `--save` to put recognized links in the dashboard’s **Research** inbox. Review the employer, posting and eligibility there before adding a job to your pipeline. This intake runs on demand and needs no credentials for local files or pasted links.

| Source | Preview command | Input |
| --- | --- | --- |
| Gmail | `python -m jobfinder.inbox gmail --label "RoleTrail"` | A custom label you apply to selected alerts and invitations |
| Email or calendar file | `python -m jobfinder.inbox interview "/private/invite.eml"` | One local `.eml` or `.ics` file |
| X | `python -m jobfinder.inbox x --query '(hiring OR referrals) Bengaluru -is:retweet'` | A recent search using your own X API access |
| Instagram | `python -m jobfinder.inbox instagram --hashtag bangalorejobs` | Recent public media for one hashtag using an approved Meta app |
| Telegram | `python -m jobfinder.inbox telegram` | Links sent or forwarded from your own account to a dedicated bot |
| Copied links | `python -m jobfinder.inbox links "https://www.indeed.com/viewjob?jk=0123456789abcdef"` | Public posting or post links pasted from WhatsApp, LinkedIn, Indeed, X, Instagram or Telegram |

The links command accepts several quoted URLs or blocks of text. For a private message, copy just the public posting or post URL so the conversation does not appear in shell history. Direct LinkedIn, Naukri, Indeed, Greenhouse, Lever, Ashby, Workday and Amazon Jobs posting URLs are recognized. Social intake also supports direct post links on X, Instagram, LinkedIn and public Telegram channels. Redirect links and private invitation links are skipped. Only canonical link identifiers and generic source and title labels are retained. Saving a Gmail lead also stores hashes used to deduplicate messages.

## Gmail and optional Google Calendar

Create a personal Google Cloud project, enable the Gmail API and optionally the Calendar API, and configure consent for the Google account you intend to use. If the app is in Testing, add that account as a test user. A test-user grant may expire and need renewal. Create a refresh credential separately for each scope below. As one setup option, create a web OAuth client with `https://developers.google.com/oauthplayground` as an authorized redirect URI. In Google’s OAuth Playground settings, select **Use your own OAuth credentials**, enter the client details, request offline access for just one scope, authorize the intended account, and exchange the authorization code. Use a separate OAuth client for Calendar so each grant can retain its own scope. [Google OAuth documentation](https://developers.google.com/identity/protocols/oauth2/web-server) · [OAuth Playground](https://developers.google.com/oauthplayground/)

| Connection | Scope | Environment variable pointing to the private JSON file |
| --- | --- | --- |
| Gmail | `https://www.googleapis.com/auth/gmail.readonly` | `JOBFINDER_GMAIL_OAUTH_FILE` |
| Calendar | `https://www.googleapis.com/auth/calendar.events.owned` | `JOBFINDER_CALENDAR_OAUTH_FILE` |

Create each credential file outside the checkout with this shape. Set owner-only access on the file such as `chmod 600 /private/roletrail-gmail.json` on Unix or a private account directory on Windows. Set its environment variable in the shell that runs RoleTrail.

```json
{
  "client_id": "your OAuth client ID",
  "client_secret": "your OAuth client secret",
  "refresh_token": "your refresh token for this scope"
}
```

In Gmail, create a custom label and apply it only to messages you choose to import. The command requests the first page of up to 10 messages from that label by default and accepts `--limit` from 1 to 20. After review, remove the label manually from processed messages to reach another batch. Gmail grants the app mailbox-wide read permission. The program itself lists and fetches by the custom label you supplied, and leaves labels and message state alone. Message bodies and attachments stay in memory for parsing and are discarded at exit. [List Gmail messages](https://developers.google.com/workspace/gmail/api/guides/list-messages)

### Review a confirmed interview

The preview prints the exact date and time range in UTC and a selection fingerprint. The invitation must contain a calendar event with an interview in its summary, confirmed status, a start date and time, an end date and time, and UTC or a recognized IANA time zone. Nonexistent or ambiguous local times and recurring, all-day or date-free events are skipped. A cancellation, tentative update or conflicting revision present in the same batch can suppress the time. Review the current invitation in Gmail before importing. On Windows, the repository requirements include the IANA time zone database.

Choose one fingerprint from the preview. You can create a new local calendar file and review it before importing it into the calendar app of your choice.

```shell
python -m jobfinder.inbox interview "/private/invite.eml"
python -m jobfinder.inbox interview "/private/invite.eml" --select FINGERPRINT --export "/private/interview.ics"
```

With the optional Calendar credential, make a private copy directly on the authorized account’s primary calendar. Use the same `--select` and `--export` or `--calendar` arguments after `gmail --label "RoleTrail"` for a Gmail source. A changed time has a different fingerprint. Copies use the title **Interview** and contain the confirmed time only. The Calendar import does not send invitations or carry across attendees, meeting links, descriptions, or organizers. Existing copies with the same calendar ID are reused when their times match. Review a changed or cancelled copy directly in Calendar. [Google Calendar events import](https://developers.google.com/workspace/calendar/api/v3/reference/events/import)

```shell
python -m jobfinder.inbox interview "/private/invite.eml" --select FINGERPRINT --calendar
```

## X, Instagram and Telegram

- **X.** Provide an API bearer token in `JOBFINDER_X_BEARER_TOKEN`. The command queries one page of recent public posts and accepts `--limit` from 10 to 100. The search API can consume quota or paid credits even during preview. Post text and profile fields are excluded from the local database. [X recent search](https://docs.x.com/x-api/posts/search/quickstart/recent-search)
- **Instagram.** Use a Meta app with approved Instagram Public Content Access and `instagram_basic`, and an Instagram Business or Creator account linked to a Facebook Page. Set `JOBFINDER_INSTAGRAM_ACCESS_TOKEN` to the approved token and `JOBFINDER_INSTAGRAM_USER_ID` to the numeric Instagram professional account ID. The command queries one hashtag and one page of recent public media, requests only permalinks and accepts `--limit` from 1 to 50. API quota applies to previews as well. With a personal Instagram account, paste public post links into the links command or send them to the Telegram bot. [Meta hashtag search](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-facebook-login/hashtag-search)
- **Telegram.** Create a dedicated bot using BotFather and set `JOBFINDER_TELEGRAM_INTAKE_TOKEN` to its token. Set `JOBFINDER_TELEGRAM_OWNER_ID` to your own numeric Telegram user ID. Send or forward selected posts to the bot’s private chat. The command uses a single bot inbox read and only processes messages from that user ID in that private chat. It never replies or acknowledges updates. Telegram keeps pending updates for up to 24 hours, and intake reads up to the first 100 at a time. Use a dedicated bot without a webhook or a competing poller. [Telegram Bot API](https://core.telegram.org/bots/api#getupdates)

Keep credentials, private mail, generated calendar files and the working database outside Git. Removing the environment variables disables the connection for future runs. You can revoke access in the provider’s account or developer settings.
