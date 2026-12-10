# Privacy and local data

Keep your private LaTeX résumé in `master/resume.tex` and put personal profile settings in `jobfinder.yml` or `.env`. These paths are excluded from Git. Keep company intake archives, mail exports, application history, credentials and generated files on your machine. Review staged changes before publishing.

The app binds to loopback by default. When you choose to tailor a résumé, the configured language-model provider receives the selected inputs. Discovery, research imports and tracking work without a model key. Email delivery requires your own SMTP settings. Review the exact résumé and destination for each application. Use the employer site or the opt-in application email flow when the posting invites emailed résumés. [Sending and account setup](agent-team.md)

Only enable the [inbox](inbox.md) sources you intend to read. Keep OAuth files, invite files and personal bot tokens outside the checkout. The Gmail command filters by label even though the underlying read permission is broader. The calendar command requires an explicit selection. Check the date, time zone and possible duplicates first.

Review the [connection previews](connections.md) before writing application metadata to Notion or sending a personal digest. Back up the SQLite ledger with writers stopped. Protect the backup, import ZIP and Excel exports as private records.

See the [workbench setup](workbench.md), [remote access](remote-access.md) and [application tracker](application-tracker.md).
