# Bring an email alert into RoleTrail

Use this when you receive a job alert on LinkedIn, Naukri, Indeed or a company portal, or you want a recruiter follow-up to appear in an existing application's history. The offline importer handles individual email files you select. Keep original emails in a private folder outside the checkout. For custom-label Gmail intake and interview calendar export, see [Inbox intake](inbox.md).

## Job alerts

1. Export the individual message as an `.eml` file with your mail client's download or save-original option.
2. From the checkout with its virtual environment active, preview the links.
3. Review the output. Add `--save` to place those links in the dashboard's **Research** inbox. Nothing is added to the jobs table or counted as applied.

```shell
python -m jobfinder.mail_import "/private/alerts/example.eml"
python -m jobfinder.mail_import --save "/private/alerts/example.eml"
```

A saved link is a lead. Open it yourself, confirm the employer and that the role is open, then use the canonical employer posting in your normal workflow. A portal domain alone does not establish that a listing is genuine.

The importer accepts recognised direct posting paths on LinkedIn, Naukri, Indeed, Greenhouse, Lever, Ashby, Workday and Amazon Jobs. It keeps the `jk` posting identifier on direct Indeed links and drops tracking query parameters, fragments, redirect links, profile pages, private candidate-status URLs and unrecognised hosts. Outlook Safe Links and other email redirects are never expanded. If a legitimate alert has only a wrapper, open the posting yourself and paste its public URL into the Research inbox. Links in image-only buttons and attachments are skipped. An HTML anchor with visible text is checked using its destination. The label and email subject are never copied.

## Recruiter replies and follow-ups

Find the application ID in **Application tracker**, then preview a single email with the ID and event type. Verify the match before saving.

```shell
python -m jobfinder.mail_import --kind recruiter --application-id 42 "/private/alerts/reply.eml"
python -m jobfinder.mail_import --save --kind recruiter --application-id 42 "/private/alerts/reply.eml"
```

The resulting history entry records when you linked it. If the email contains a usable date with a timezone, the entry also shows that date, labelled unverified. Importing never changes the application stage, submission time, first-response counter, résumé or follow-up date. Record those separately after checking the message. Email content and company-name matches never choose an application. A repeated import can attach a previously unlinked email to one application. It cannot silently change an existing link.

## Privacy and limits

The default preview neither opens nor creates a database. Saving stores posting URLs, generic source labels, digest values used to detect repeated messages, and any application ID you explicitly selected. The sender, recipient, subject, bodies, attachments, filenames and raw Message-ID are excluded. Login credentials and message uploads are unnecessary. The original file stays wherever you saved it.

Each batch accepts up to 20 individually named files. Each file is limited to 2 MB, a 500 KB decoded body per text alternative, and at most 100 distinct supported posting links. Additional bounds limit MIME nesting, HTML nesting and link candidates. Oversized or malformed batches fail without saving a partial set. A repeated Message-ID or identical file does not create duplicate research links or history entries. The `--db` option can target a separate private SQLite store for testing.
