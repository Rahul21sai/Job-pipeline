# How the job search works

See [the architecture and rollout](architecture.md) for the data model, [research decisions](research-decisions.md) for the sources behind the design and [the first session](../README.md#your-first-session) to start.

The goal is a useful daily shortlist for someone in India pursuing software development or applied AI. The first decision each morning is which opening deserves a closer read. Company popularity alone cannot answer that question.

| Step | What comes in | Decision | What you get |
| --- | --- | --- | --- |
| Collect | Company lists, startup portfolios, public hiring posts, opt-in job alerts and weekly funding stories | Keep the original source and merge repeated company labels conservatively. A product name or salary graphic can be useful even when the employer is uncertain. | A searchable research watchlist with links and provenance |
| Check | Official job boards and manually checked employer listings | Capture the title, job ID, application link, posting date when available and first observation. Preserve distinct roles when an employer uses a shared careers page. | An opening you can recheck and a record of which sources responded |
| Prioritize | The job description, genuine development experience, work location and employer pay evidence | Look first for SDE I, SDE II or applied AI with a plausible experience match. Separate India local, explicitly permitted remote and overseas restrictions. Flag conflicts for review. | A shortlist with a reason to apply, clarify or skip |
| Apply and follow up | One selected job and the candidate’s own work history | Prepare a readable résumé and check each claim. Review application questions, attach the exact PDF and submit on the employer site. Record the outcome when it happens. | Application history, résumé version, follow-up dates and exportable records |

## What runs automatically

The broad scan runs the configured source adapters. The priority watcher can poll a small set of selected employer boards at a shorter interval. An employer imported from a screenshot starts as a research lead. It only gains automated board coverage after a working source for that employer is configured. Use the scan status and the real source register when evaluating coverage. A failed scan or a quiet source does not prove that the employer has no jobs.

The app labels startup and Fortune 500 employers only when its evidence file contains support. Salary decisions use employer data and a comparable pay period and currency. Do not compare a social claim about total compensation with an employer’s annual base salary. A general “remote” listing without eligible countries goes into review.

## What the applicant controls

On a personal machine, preview a scan, inspect its matches and set local notification credentials before enabling delivery. A verified employer description can change after the latest observation. Reopen it before applying. Never promote a saved post directly to a submitted application. Keep a copy of the PDF actually sent and record the submission time. Check due follow-ups in the tracker or daily digest.

The app does not read signed-in social accounts in the background. It supports manual research links, exported alert emails and configured public feeds. The application tracker can export an Excel workbook without a connected account.

## First-week check

Review last successful scans, failed sources and the number of openings with clear work-location evidence. Compare new-to-you listings with employer publication dates where available. After submitting real applications, use the tracker to compare responses across sources. Expand the active board list in the areas that produce eligible roles.

See the [workbench setup](workbench.md), [market and pay rules](market.md), [priority alerts](priority-watch.md) and [application tracking](application-tracker.md).
