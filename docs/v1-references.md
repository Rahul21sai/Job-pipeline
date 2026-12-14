# RoleTrail V1 · What saves time when applying

Review date · 15 December 2026

The applicant currently spends about 5–10 minutes per form. The best place to save time is repeated typing and rechecking the same job across tools. Keep the decision about the employer, answers and résumé together.

## What the public products show

| Product | Public evidence | Design choice for RoleTrail |
| --- | --- | --- |
| [GoGetJob.fit](https://gogetjob.fit/) | The site presents Rozgar Autopilot. It asks for a résumé PDF, offers up to ten founder or recruiter matches per scan and describes sending individual drafts from the applicant’s Gmail. | Reuse approved résumé evidence for a short introduction. Keep outreach and a verified application as separate activities. |
| [Hiring Right Now](https://hiringrightnow.com/) | Its page description offers a LinkedIn profile or four short answers. The [founder’s launch notes](https://www.producthunt.com/products/hiring-right-now) describe a startup shortlist, a founder to contact and an email draft for a strong match. | Start with a short profile. Explain the match with one relevant work example and give the user a next step. A company lead can exist before an opening. |
| [Rozgar Jobs](https://www.rozgarjobs.in/) | Role and city pages lead to job details, a referral request, interview practice and an employer application link. Its [extension](https://www.rozgarjobs.in/extension) describes matching, missing skills and saving jobs. A [Bengaluru AI listing](https://www.rozgarjobs.in/job/capco-ai-engineer-22174) stated 6–10 years despite the site's entry-level focus. | Retain the posting ID, last check and direct employer link. Prefer the job’s stated minimum over a list category or model score. |

These observations come from public pages and descriptions. No personal profile or résumé was uploaded. The examples establish discovery, preparation and outreach patterns. They leave the vendors’ internal scoring and actual submission outcomes unverified.

## What the source projects demonstrate

- [ApplyPilot’s CLI](https://github.com/ibarrajo/ApplyPilot/blob/main/src/applypilot/cli.py) separates discovery, enrichment, scoring, tailoring and PDF generation from an application command with its own dry run. Keep preview available even when submission is enabled.
- [AIHawk’s entry point](https://github.com/pillow34/aihawk/blob/main/main.py) loads a candidate profile and résumé into the application process. Reuse confirmed answers and identify which responses still need the applicant.
- [Multi-agent job hunter’s posting check](https://github.com/piyush-eon/multi-agent-ai-job-hunter/blob/main/scripts/check-posting.mjs) resolves employer postings on Greenhouse, Lever and Ashby. A dedicated verification step can check for changes before a helper touches a form.

Public discovery and employer integrations have different credentials. [Lever](https://github.com/lever/postings-api#apply-to-a-job-posting) and [Greenhouse](https://docs.greenhouse.io/job-board.html#authentication) require credentials for direct application API writes. [Ashby’s posting feed](https://developers.ashbyhq.com/docs/public-job-posting-api) includes an application URL. For an individual job seeker, use a supported employer-hosted form. Leave employer API keys out of applicant setup.

## V1 acceptance criteria

1. Display the employer, current posting, proposed answers and exact approved PDF together. Stop on conflicting identity, changed requirements, an already-submitted job or missing required information.
2. Offer one explicit approval for one application. Let the assistant perform the final action on a supported form. Return unsupported layouts, sign-in challenges and unresolved consent to the applicant.
3. Record the attempt once. Preserve an uncertain result for reconciliation when confirmation is missing. A button click alone cannot establish a successful submission.
4. Compare equivalent manual and assisted forms using fictional applicants. Measure active time from opening the form to confirmation, fields corrected, handoffs, uncertain outcomes and duplicates. Keep network waiting time separate. The 5–10 minute baseline is the applicant’s estimate. Report actual savings only after timing comparable trials.

## Baseline comparison

[REA](https://github.com/morluto/rea) inspected the six files extracted from RoleTrail’s extension download at the start of the V1 work (version 1.2.0). All three JavaScript files parsed. The packaged [popup](https://github.com/Rahul21sai/Job-pipeline/blob/843d7196d2855ee0d564eecfce4c1137ec9d1ddc/tools/apply-assist/extension/popup.mjs) and [packet validator](https://github.com/Rahul21sai/Job-pipeline/blob/843d7196d2855ee0d564eecfce4c1137ec9d1ddc/tools/apply-assist/extension/packet.mjs) show the existing preview and selected-field fill tied to a specific posting and browser document. This static check leaves dynamic browser behavior and live employer acceptance unverified.

REA evidence ID · `ev_9de2e7ed30564d3f8e1ce44292ee661d859eb4737784075d36364a6339b2d30e`
