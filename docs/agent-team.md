# Use the RoleTrail agent team

Open **Agent team** in the local dashboard. Choose a vacancy from the catalog to work on that opening, or leave the selection empty to check sources. The manager calls eight specialist tools against the same private SQLite workspace. Routing and collection work without a model subscription.

| Specialist | Work it can perform | Where you decide |
| --- | --- | --- |
| Job boards | Poll due, enabled employer sources. Return the actual source results, including partial coverage. | Enable the employer-board schedule and choose the employers to monitor. |
| Social research | Poll enabled Gmail, Telegram and Instagram sources and summarize unreviewed leads. Keep provenance across repeated links. | Select accounts or paste individual links, then verify the actual employer opening before promoting a lead. |
| ATS résumé | Create a job-specific draft from your saved master. Check the generated single-page PDF by extracting its words and comparing them with the reviewed draft in reading order. | Supply the initial master, review the evidence and approve an exact version. Keyword overlap and PDF readability answer different questions. |
| Applications | Check the selected vacancy and draft. Open reviewed autofill for supported employer forms. A captured Greenhouse, Lever or Ashby posting whose full employer description gives a supported instruction to apply by email can also offer submission from RoleTrail. | Review the destination and exact PDF before sending an email application. Complete screening and consent on the employer site. Submit manually or [approve one supported Lever attempt](workflow-agent.md#optional-one-time-submission-on-lever) and verify the result. |
| Screening answers | Find a résumé bullet that supports a technical application question. Use **Find an example** after approving the latest résumé for an active, unsubmitted vacancy. | Check the example and copy it manually. Personal declarations, work eligibility and numeric answers stay with you. |
| Follow-up planner | Review a confirmed submission, the latest stage, a reply and any existing review date. | Open the linked tracker record to change or add a reminder. The specialist never contacts anyone or edits the record. |
| Cold email | Open the vacancy's outreach history and build a message from a named recipient and a concrete work sample. Prepare one message for the mail client or send through configured SMTP. | Review the address and edited message, then choose whether to send it. |
| LinkedIn connections | Match people from your own LinkedIn connections export by employer, or open native People search. Select a profile and prepare a vacancy-specific connection note. | Choose the person in LinkedIn, review the note and send from your account. Record the action in RoleTrail afterward. |

**Delegate next task** asks the manager to run one specialist. **Run review cycle** checks due board work, then social work, then at most one selected-vacancy step. It stops at the first failure, missing input or review decision and links to the relevant workspace. Review, approve or correct the input before starting another cycle. Replaying the same request returns its original result. The manager's run history and tracker keep tool execution, drafts, SMTP acceptance and applicant outcomes distinct.

## Answer a screening question

1. In **Agent team**, select the vacancy. Approve the résumé in Studio first.
2. Under **Screening answers**, choose **Find an example**. Paste a question such as “Describe a service you built with Python.” Include the technologies the employer asks about.
3. Choose **Draft answer**. RoleTrail looks for an approved bullet containing all recognized skills in the question. It shows the original wording, résumé version and line number. If there is no supporting bullet, supply your own verified example.
4. Review the wording and context before using **Copy excerpt**. The specialist never fills a field or submits a form.

Matching works offline. On a local installation you may opt in for a single question to let your configured model provider rank multiple matches. The request can include the question and up to five matching bullets. It can use paid credits. Leave it off for private material. The model can choose a line number only. A missing key, failure or invalid selection leaves the local match in place. The team history saves a request digest and references to the version and line, without copying the question or excerpt.

## Plan a follow-up

After you record a submission, the manager checks the **Follow-up planner**. An existing review date takes precedence over the suggested one-week interval. If you have a response or an upcoming screen or interview, the planner directs you to that step. It respects completed and cancelled reminders and closed stages. A suggested date is for your own review. Only you can set the reminder in Applications.

## Design choices from the resource review

| Reference | Idea used in RoleTrail |
| --- | --- |
| [AI Job Search](https://github.com/ai-job-search-dev/ai-job-search) and the [six-agent job hunter](https://github.com/piyush-eon/multi-agent-ai-job-hunter) | Give discovery, assessment, preparation and outreach independent responsibilities. Return the assigned specialist and the outcome to the manager. |
| [AIHawk](https://github.com/pillow34/aihawk) | Keep the approved application artifacts attached to a specific vacancy. Compare the actual exported PDF with its approved text. |
| [JobSync](https://github.com/Gsync/jobsync) and [career-ops](https://github.com/career-ops-hq/career-ops) | Keep an applicant-visible history and an explicit next action for each opening. Record the difference between a drafted message, attempted delivery and confirmed action. |

## Configure only the accounts you use

| Capability | What to enter on your own computer |
| --- | --- |
| Employer boards and résumé studio | Most public ATS adapters and local PDF generation work without an account. Enter job preferences and a plain-text master résumé in the local app. |
| Gmail intake | In **Account settings**, configure a Google Desktop OAuth client, grant read access and select a custom label. The Gmail grant permits mailbox reads and the collector limits its own queries to that label. |
| Outbound email | Configure your personal SMTP sender, host, port, TLS mode and provider-supported credential. In the checkout's private `.env`, set `JF_OUTREACH_SMTP_ENABLED=true` for recruiter mail or `JF_APPLICATION_SMTP_ENABLED=true` for applications. Each option is independent and off by default. Restart the app after editing the file. |
| LinkedIn | Sign in to LinkedIn in your own browser for native People search and sending. To search existing contacts locally, choose your LinkedIn Connections.csv in Outreach. The browser keeps those rows in memory. |
| Social collection | Telegram takes a dedicated intake bot token and your numeric Telegram user ID. Leave paid X searches for V2. Instagram uses the professional account ID and a token with the required hashtag access. Enable each schedule separately. |
| Optional tracker and AI | For a Notion mirror, configure an integration scoped to your tracker and its data source ID. The optional model-based tailoring workflow uses the provider key you select. |

Use **Account settings** on the loopback dashboard for its supported credentials. Keep any remaining settings in the private local environment. The public repository, resource workbook, CI jobs and chat do not need account secrets. Read the [account setup and checks](connector-setup.md) for provider-specific details.

## Audit and repeat the evaluation

| Issue seen in the original workflow | Regression check |
| --- | --- |
| The workflow screen opened tools without a common run history. A retry could be mistaken for a second job. | Dispatch the same request twice. Verify a single result and one external attempt. Change the vacancy and verify that the old request ID is rejected. |
| On mobile, the command box preceded the vacancy picker and the catalog lacked a team link. Desktop navigation could also lose the selected vacancy. | Start at Home, open a catalog job, then visit the team and both outreach channels. Check the employer and role at mobile and desktop widths. |
| A PDF could fit visually while text extraction lost a contact detail or reordered words. | Run the résumé suite against a valid wrapped PDF and deliberately damaged or reordered text. Inspect the actual exported PDF. |
| A collection or delivery failure could look like a finished task. | Inject a partial scan and interrupted mail acknowledgement. Confirm that the next action directs the owner to review and that replay does not send twice. |
| An older applied record and a newer prepared record could allow a duplicate email application. A manual record at the same URL could belong to another role. | Seed both legacy histories, attempt a send, and verify zero SMTP attempts and unchanged records. Repeat with a unique matching draft to verify a valid send still works. |
| Two similar outreach rows could share a preview ticket and update the wrong row. | Attempt to reuse a preview with a different ledger ID. Check that the message remains unsent and both rows retain their original state. |
| A slow browser version probe could fail unrelated dashboard tests in Linux CI. | Exercise the shared browser fixture with the configured CI executable. Windows and Ubuntu run the offline suite. Linux also exercises the packaged browser assistant. |

From the repository root, run `python -m pytest tests/ -q`, `python -m ruff check`, and `node --test tools/apply-assist/tests/*.mjs`. See [contributing](../CONTRIBUTING.md) for the environment. The cases use fictional applicants, jobs and provider responses. The [research register](research-decisions.md) documents the source material behind the workflow.
