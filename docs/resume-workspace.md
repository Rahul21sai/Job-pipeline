# Résumé studio

Open **All jobs** or **For you**, open a role and select **Prepare résumé**. An imported opening can be used before it has a corresponding application or workbench record. The studio also opens at **/resume** and lists recent versions.

1. Paste your master as plain text. Put your name on the first line, keep employer names, titles and dates on their own lines, and prefix achievement bullets with a dash. **Use my last saved master** reuses your most recently saved master on this device.
2. Review the captured description and paste the full employer text if necessary. **Prepare draft** saves both inputs and selects complete master bullets that mention recognized skills in the description. It retains non-bullet context in the original order. When the description offers no usable signal, it keeps the whole master.
3. Read the draft, remove or restore full master bullets, and choose **Save edits**. Correct factual wording in the master and prepare a new draft. The coverage panel shows the matched count over the same job-description vocabulary in both versions, gaps, and the line of text supporting each match. This measures literal vocabulary coverage. Equal scores are common when tailoring the full master down to a page.
4. Confirm that you checked every claim, then approve that version. The studio measures text with the export font, renders the single-page PDF, extracts its text and compares all words in order against the selected draft. It checks the actual bytes again when you download. A layout or unsupported-glyph message explains why a PDF cannot be produced. UTF-8 text remains available for every approved version. The studio keeps historical text and job-description snapshots under **View version**.
5. After you actually submit an application, use **Open application tracker** to record it. Preparing, approving and downloading a résumé do not create an application.

## Private storage and version history

Master text, job descriptions, drafts and review timestamps live in the workspace SQLite database on your computer. They are readable by anyone who can read that database. Treat database copies and backups as personal data. The studio uses loopback connections and local same-origin actions. A model key, internet connection and external document service are unnecessary.

Each saved edit creates a new unapproved version. Identical retries reuse the original version. Competing saves against the same parent prompt the second editor to reload. When a captured opening acquires a verified catalog alias, either job link opens its saved history. Each version retains the source snapshot and vocabulary used to prepare it.

## Verification

Run from the repository root after installing the normal dependencies.

    python -m pytest tests/test_resume_workspace.py -q

The suite uses fictional candidates and employers. It exercises an imported-only role, a later ATS alias, concurrent writes, PDF text extraction and page count, unsupported glyphs, overflow, tampered edits and local access checks.
