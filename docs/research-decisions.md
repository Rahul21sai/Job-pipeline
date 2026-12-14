# What shaped RoleTrail

The research question was which parts of a job search should run automatically, which need evidence and where the applicant should make the decision. A creator’s demo can suggest a useful feature. Only a verified interface and an actual run can establish coverage for a specific installation.

## Eight video workflows

The videos were reviewed through their descriptions and transcript sections, with creator notes and repositories where available. The product decisions below are independent of creators' volume or success claims.

| Walkthrough | What to keep | How RoleTrail handles it |
| --- | --- | --- |
| [Mayank’s Claude workflow](https://www.youtube.com/watch?v=V_OlWyt8g7I) and [companion project](https://github.com/mayankjoshii/claude-job-skill) | Group material by job, keep the employer ID and link, check the inbox for status. | Preserve posting evidence and versioned application records. Do not turn a generated document into a submission. |
| [Aevy TV on Firecrawl](https://www.youtube.com/shorts/PzJaG49GRtE) | Collect structured fields and show missing skills. | Start from the employer's structured data. Use a missing field as a review prompt. No hosted crawling account is required. |
| [Somya on finding hiring managers](https://www.youtube.com/shorts/AOgvN2ePeRM) | A specific recipient and relevant reason make a draft useful. | Keep contacts under applicant control. Avoid bulk profile harvesting. |
| [Vishal on Naukri](https://www.youtube.com/watch?v=QpjOzO3Wrtk) | Compare the profile with the job, show why jobs were skipped, require confirmation. | Accept direct alert links. Let the applicant sign in, answer questions and submit. |
| [RoadsideCoder’s n8n flow](https://www.youtube.com/watch?v=L5OmrG7z44c) and [written guide](https://roadsidecoder.hashnode.dev/i-built-a-job-hunting-bot-with-n8n-complete-guide) | Scheduled intake, extraction, ranking, one tracker row and selective alerts. | Use Python and SQLite to preserve history even when a board or a notification service fails. |
| [Six specialist agents](https://www.youtube.com/watch?v=isa55iH8aj4), [notes](https://notes.roadsidecoder.com/notes/claude-code-job-hunting-agents) and [code](https://github.com/piyush-eon/multi-agent-ai-job-hunter) | Keep the vacancy, evaluation, evidence and next task together. | Separate search, assessment, preparation, outreach, tracking and interview intake. Most decisions are deterministic. |
| [Pratyush’s job search](https://www.youtube.com/watch?v=hSDo59FppOU) and [companion project](https://github.com/perryvegehan/PWP_jobhunt) | Filter before model calls. Keep the daily read short. | Evaluate location, role, seniority and years using explicit evidence. Inspect source failures alongside result counts. |
| [Hassan’s automation](https://www.youtube.com/watch?v=qs1dg_3jc7k) and [companion project](https://github.com/AIwithhassan/ai-job-hunt-with-egolite) | Preserve local outputs when spreadsheet delivery fails. | Keep a local ledger with Excel export and an optional one-way Notion projection. |

### Additional walkthrough and guides

- [Mahima Hans on LinkedIn settings](https://www.youtube.com/watch?v=_HQa19zR6Do) opened on the second check. Her chapters at 1:29 and 3:35 informed the review of searchable role names, locations and links between skills and real experience. Visibility and profile-sharing choices belong to the applicant.
- [PrepKit](https://prepkit-arsh.web.app/#/guides) separates career stage and location. Its mid-career guidance is a manual preparation reference. [VishnuAI](https://www.vishnuai.in/ai-job-roles) lists potential AI employers. [Jobs24x](https://jobs24x.com/) and [The Job Application Kit](https://superprofile.bio/vp/job-application-kit) expose public descriptions. No paid product or gated content was tested. [Jobs in the Wild](https://jobsinthewild.tal.af/) and Remjobs failed DNS resolution.
- [REA](https://github.com/morluto/rea) supplied a method for distinguishing observed interactions from inferred implementation. The live public pages supplied the visible field order and links. A separate local scenario tested the new catalog. No third-party service internals are assumed.

## Public posts and projects

- The [Codebasics Instagram reel](https://www.instagram.com/reel/DgsOMSaNudZ/) argues for showing real work publicly. In a referral request, use one relevant demo or repository and say what you implemented. Avoid posting, messaging or claiming authorship automatically.
- The [Vasu post](https://x.com/Vasu_Devs/status/2051770363986825224) points to [JustHireMe](https://github.com/vasu-devs/justhireme). Use a private evidence base, role-specific screening and a record of decisions. The [second X post](https://x.com/alfamohammed141/status/2128618605411717262) suggests searching across employer ATS domains. Both posts were reviewed through indexed copies.
- [Career Ops](https://github.com/career-ops-hq/career-ops), [AI Job Search](https://github.com/ai-job-search-dev/ai-job-search) and [JobSync](https://github.com/Gsync/jobsync) informed skip reasons, separate draft and review steps and a single application history. [AIHawk](https://github.com/pillow34/aihawk) demonstrates repetitive form filling. The local assistant previews blank contact fields only.
- The open-source comparison in the screenshots suggested employer monitoring from [FreeHire](https://github.com/strelov1/freehire) and [JobHunt](https://github.com/jamerst/JobHunt), review interfaces from [Reactive Resume](https://github.com/reactive-resume/reactive-resume) and [CareerPulse](https://github.com/tcpsyn/CareerPulse), and email organization from [CareerSync](https://github.com/Tomiwajin/CareerSync). [JobNavigator](https://github.com/vesaias/JobNavigator), [LangHire](https://github.com/jaimaann/LangHire), [JobSentinel](https://github.com/cboyd0319/JobSentinel) and [ApplyPilot](https://github.com/ibarrajo/ApplyPilot) were product comparisons. No external agent or browser automation package is required by this workflow.

## Evidence boundaries

A walkthrough can inform a workflow without proving performance. All eight recent YouTube links opened. The review sampled player frames and transcripts and did not include complete continuous playback. Two X posts were available through indexed copies. Some other supplied resources could not be verified. A linked repository is a design reference unless an implementation and its tests appear in this checkout. No installation connects to every website in a comparison list.

The [Startups Map jobs page](https://startupsmap.co.in/jobs) is also a manual discovery source. A readable referral post or directory result still needs an employer check. The earlier contact directories were excluded from intake. The applicant owns all outreach decisions.

## Source decisions

| Input | How to use it | What to verify |
| --- | --- | --- |
| [Greenhouse](https://developers.greenhouse.io/job-board.html), [Lever](https://github.com/lever/postings-api), [Ashby](https://developers.ashbyhq.com/docs/public-job-posting-api), configured Workday and Oracle sites | Collect public listing fields and fetch details where supported. | Check each source's latest response, identity, expiry and location. A successful network request can still contain unusable data. |
| [Himalayas](https://himalayas.app/api), [We Work Remotely](https://weworkremotely.com/), [Remjobs](https://remjobs.work/) | Try the India-filtered Himalayas API when enabled. Use other boards as research leads. | Confirm allowed countries, time zones, payroll and source attribution. Remjobs could not be independently verified during review. |
| [HiringCafe](https://hiringcafe.com/), [JustHireMe](https://github.com/vasu-devs/justhireme), [Jobright](https://jobright.ai/), [Jobs in BLR](https://jobsinblr.in/), [TechReferrals](https://techreferrals.in/) | Find missed vacancies or referral opportunities. | Check the exact employer posting. Jobs in BLR opened in Chrome. The [local importer](job-catalog.md) supports saved cards and job details. |
| [Wellfound](https://wellfound.com/jobs), [YC Jobs](https://www.ycombinator.com/jobs), [Cutshort](https://cutshort.io/), [Instahyre](https://www.instahyre.com/) | Search for early-career engineering teams, including sources mentioned in additional Instagram job-platform posts. | Verify company-authored details. Do not assume a public collection API exists. |
| [Startup maps](https://startupsmap.co.in/) and [Bengaluru startup map](https://www.bangalorestartupmap.com/) | Build a company watchlist and follow the employer's careers page. | A promotional partnership or funding round is a research signal only. |
| [Aarivi](https://aarivi.com/), [Monid](https://monid.ai/lp/job-search), [Wobo](https://www.wobo.ai/), [PrepKit](https://prepkit-arsh.web.app/#/guides) | Compare contact research, assistance and interview preparation. | Treat claims as product descriptions. PrepKit opened in Chrome and provides guides by region and career stage. No contact imports or purchases are needed. |
| LinkedIn, Indeed and Naukri | Use job alerts, recognized posting URLs and manual saved links. | A redirect, private profile, login page or recruiter screenshot cannot establish that a vacancy remains open. |
| Instagram, X and Telegram | Copy a public link. Instagram and Telegram also support authorized API access. V1 keeps X manual. | Verify job title and employer URL separately. Restrict Telegram intake to the owner's private bot conversation. |

The supplied cold-email examples illustrate a company-specific observation, a relevant proof point and a request. For an engineering job, a short message can carry all three. The résumé and scoring screenshots also suggest keeping an explicit list of gaps and a final human review. Use verified work, avoid hidden keywords and distinguish keyword coverage from an interview probability.

The previous company spreadsheets, screenshot batches, role snapshots, contact resources and chat exports remain outside this repository. Only candidate-controlled input files should contain personal material.
