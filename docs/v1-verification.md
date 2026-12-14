# RoleTrail V1 pilot review

15 December 2026 · Local, single-applicant test branch `rahul`

## The daily job search

The goal is to identify worthwhile software, backend, AI and agentic AI roles, check eligibility for Bengaluru or India-accessible remote work, submit a truthful application quickly and follow up with the exact evidence. Balaji’s [plan](../plan.md) prioritized proving that loop with a small set of employer boards, reliable alerts and restart recovery. The branch includes his work through [07191a8](https://github.com/Rahul21sai/Job-pipeline/commit/07191a8e0b39642871a1017ac212fe514ff40c6d) and the [opportunity review changes](https://github.com/Rahul21sai/Job-pipeline/pull/9) on the [15 December main snapshot](https://github.com/Rahul21sai/Job-pipeline/tree/backup/main-2026-12-15).

Start with [the setup guide](v1-setup.md). Test locally using a new checkout. Keep a separate backup of personal records before switching any existing installation.

## What ran

| Area | Evidence | Boundary |
| --- | --- | --- |
| First visit and discovery | Local Chromium started with an empty catalog. A click fetched 284 listings from HackerRank, Observe.AI, Groww, G2 and Paytm in 30.76 seconds. Three appeared in For you under the test preferences. | Public reads. Counts are a snapshot, and a recommendation still needs review. The first visit does not need mail, Telegram or a model key. |
| Search and save | On 1,366 and 375 pixel viewports, **Engineer** matched 102 listings. **India** narrowed this to 69. The first result changed from a product management role to a security engineer after the sort fix. Checked alphabetical order, details, saved-only view and reloading a bookmark. | All jobs includes other disciplines, seniorities and locations. These counts are search hits. |
| Eligibility and reliability | All 38 original pilot, listing, queue and applicant regression checks passed again. Additional tests cover edited requirements, withdrawals, expired deadlines, relists, incorrect clocks, changed preferences, duplicate applications and earlier manual receipts. | Faults and delivery providers were simulated. A failed feed is distinct from a successful empty feed. |
| Real opening, fictional applicant | Searched **G2 Data Platform**, opened Data Platform Engineer II in Bengaluru, loaded its 7,771-character description and approved a one-page PDF. Recorded a simulated submission and 19 December follow-up. After deleting the downloaded file and restarting the browser and server, a phone-width session recovered the same 41,605 bytes by SHA-256, the receipt and the follow-up. For you dropped from three roles to two. All jobs retained the listing. | Isolated database copy with outbound requests disabled. One application record and one PDF. |
| Preparation and agent help | Tested résumé evidence, PDF approval, version changes, screening examples, refusal of unsupported personal claims and follow-up planning. | Model-assisted ranking was simulated. Check each fact against your own résumé. |
| One-time submit | Chromium sent a single native form POST into a local interceptor. Changed answers, mismatched PDF, duplicate requests, wrong destinations and challenged forms stopped. A separate phone-width browser test followed a pending attempt from Applications to Autofill and recorded the exact receipt. | No employer received a test application. The public Lever form inspected used hCaptcha and a scripted button. It requires manual submission. Compatibility with a live employer accepting an automated attempt remains unverified. |
| Delivery, cost and recovery | Checked local digest preview, simulated delivery, authorization, uncertain outcomes, duplicates, backup creation, verification and restore. V1 blocks live X search, even with a stored token and restored schedule. | No real email, Telegram, LinkedIn or X activity, no paid model call, and no cloud database write from these tests. |
| Code checks | Ruff passed. The extension suite passed all 26 checks. The Python suite and the Windows and Ubuntu runs are tracked in [GitHub Actions](https://github.com/Rahul21sai/Job-pipeline/actions/workflows/tests.yml?query=branch%3Arahul). | The local Linux run skips Windows-only tests, the disposable Turso integration and an optional local corpus check. |

## Workflow coverage and limits

The [60-workflow inventory](../resources/workflows.csv) includes planned extensions and optional providers. A green offline suite cannot establish that every external provider works with a specific account. The table groups related tests so failures are easier to reproduce.

| Workflow IDs | Scope | Relevant checks in [tests](../tests) |
| --- | --- | --- |
| P01–P04 | Startup, preferences, settings and board list | `test_launch_roletrail`, `test_home_dashboard`, `test_connector_setup`, `test_board_registry` |
| P05–P13 | Discovery, board polling, file intake, links and disabled X | `test_first_visit`, `test_priority_watch`, `test_crawl_pages`, `test_blr_import`, `test_inbox`, `test_v1_x_freeze` |
| P14–P20 | Identity, eligibility, changes, preparation and relevance | `test_vacancy_identity`, `test_listing_consistency`, `test_listing_probe`, `test_eligibility`, `test_catalog_ui` |
| P21–P26 | Alerts, retries, daily digest, notification controls and health | `test_alert_policy`, `test_monitor_changes`, `test_monitor_delivery`, `test_mail_digest`, `test_notify`, `test_monitor_health` |
| P27–P34 | Drafts, approval, handoff, email and recovery | `test_resume_workspace`, `test_pdf_roundtrip`, `test_autofill`, `test_application_email`, `test_approvals` |
| P35–P44 | Application records, replies, follow-ups, outreach and exports | `test_tracker`, `test_submission_identity`, `test_work_inbox`, `test_referrals`, `test_outreach_delivery`, `test_tracker_pipeline` |
| P45–P51 | Agents, briefs, schedules, hosting and recovery | `test_agent_team`, `test_agent_support`, `test_daily_delivery`, `test_hosted_collection`, `test_monitor_recovery`, `test_roletrail_pilot` |
| P52–P55 | Broader coverage, agencies, instant social alerts and push feeds | Proposals. Monitor the existing boards before adding more sources. |
| P56–P59 | Limited Lever pilot, interview practice, outage warning and backup | `test_portal_submission`, [extension checks](../tools/apply-assist/tests), `test_interview_practice`, `test_outage`, `test_backup` |
| P60 | Weekly quality review | Manual during the pilot. |

## Decision before merging

Use the next few real applications to measure active minutes per application, corrections to reused fields, which sites required manual completion, and whether the exact receipt and PDF reappear after restart. Compare with the applicant’s 5–10 minute estimate. A simulated POST does not prove time saved. Verify one personal notification on your own account before relying on it. Any duplicate, false success or lost receipt is a reason to hold the release.
