# Original source register

The 230 original entries are grouped by use. Reference numbers connect them to the source pack. The last column records the original guidance. References without a public URL preserve a name or workflow idea. Entries here document the source inventory, including earlier descriptions of posts and screenshots. Inclusion does not imply a successful live visit or a data feed. See [the implementation review](README.md) for actual collection results.

## ATS portal

| ID | Resource | Recorded use |
|---|---|---|
| R142 | [Ashby portal](<https://jobs.ashbyhq.com>) | Identify the employer tenant and confirm the full posting before considering a source adapter. |
| R165 | [Greenhouse portal](<https://job-boards.greenhouse.io>) | Identify the employer tenant and confirm the full posting before considering a source adapter. |
| R171 | [iCIMS](<https://icims.com>) | Identify the employer tenant and confirm the full posting before considering a source adapter. |
| R173 | [JazzHR](<https://applytojob.com>) | Identify the employer tenant and confirm the full posting before considering a source adapter. |
| R179 | [Jobvite](<https://jobs.jobvite.com>) | Identify the employer tenant and confirm the full posting before considering a source adapter. |
| R181 | [Lever portal](<https://jobs.lever.co>) | Identify the employer tenant and confirm the full posting before considering a source adapter. |
| R200 | [Recruitee](<https://recruitee.com>) | Identify the employer tenant and confirm the full posting before considering a source adapter. |
| R218 | [SmartRecruiters](<https://jobs.smartrecruiters.com>) | Identify the employer tenant and confirm the full posting before considering a source adapter. |
| R225 | [Workable](<https://apply.workable.com>) | Identify the employer tenant and confirm the full posting before considering a source adapter. |
| R226 | [Workday portal](<https://myworkdayjobs.com>) | Look up the employer-specific Workday site and its approved listing path. |

## Adapter reference

| ID | Resource | Recorded use |
|---|---|---|
| R58 | [Ashby](<https://developers.ashbyhq.com/docs/public-job-posting-api>) | Inspect published posting IDs, employer board names and optional compensation fields. |
| R62 | [Greenhouse](<https://developers.greenhouse.io/job-board.html>) | Use the configured employer token and preserve the employer posting URL and ID. |
| R63 R168 | [Himalayas](<https://himalayas.app/api>) | Evaluate the bounded India-filtered feed. Verify explicit time-zone and country requirements. |
| R72 | [Lever](<https://github.com/lever/postings-api>) | Keep the employer site identifier and distinct posting IDs. |
| R87 | [Workday](<https://github.com/Rahul21sai/Job-pipeline/blob/3f4293c93c7f62fb45d44a6c95c1f7caece2d404/jobfinder/discover/workday.py>) | Resolve a specific employer tenant and site before enabling its configured adapter. |

## Agency

| ID | Resource | Recorded use |
|---|---|---|
| agency-8 | [Adecco](<https://www.adecco.com/en-in/job-seeker>) | Locate the official candidate portal. Check role fit, geography and recipient before drafting. |
| agency-12 | [AMS](<https://www.weareams.com/careers/job-search/>) | Research signal only. Verify whether the provider offers a candidate channel in India. |
| agency-13 | [Cielo](<https://careers.cielotalent.com/en/jobs?country=IN>) | Research signal only. Verify whether the provider offers a candidate channel in India. |
| agency-6 | [Experis](<https://careers.experisindia.com/>) | Locate the official candidate portal. Check role fit, geography and recipient before drafting. |
| agency-15 | [Hays India](<https://hbs.hays.in/web/hbs-india/>) | Research signal only. Verify whether the provider offers a candidate channel in India. |
| agency-9 | [Kelly](<https://www.kellyservices.com/find-a-job/>) | Locate the official candidate portal. Check role fit, geography and recipient before drafting. |
| agency-3 | Korn Ferry | Locate the official candidate portal. Check role fit, geography and recipient before drafting. |
| agency-2 | [Michael Page India](<https://www.michaelpage.co.in/jobs/software-engineer/india>) | Locate the official candidate portal. Check role fit, geography and recipient before drafting. |
| agency-11 | [Randstad Enterprise](<https://www.randstadenterprise.com/careers/join-our-team/india/>) | Research signal only. Verify whether the provider offers a candidate channel in India. |
| agency-1 | [Randstad India](<https://www.randstad.in/jobs/s-it/s2-software-and-application-developers/re-karnataka/ci-bengaluru-city/>) | Locate the official candidate portal. Check role fit, geography and recipient before drafting. |
| agency-7 | [Robert Walters India](<https://www.robertwalters.in/jobs.html>) | Locate the official candidate portal. Check role fit, geography and recipient before drafting. |
| agency-14 | [Taggd](<https://taggd.in/careers/>) | Research signal only. Verify whether the provider offers a candidate channel in India. |
| agency-5 | [TeamLease Digital](<https://business.teamleasedigital.com/services/>) | Locate the official candidate portal. Check role fit, geography and recipient before drafting. |
| agency-4 | [TEKsystems](<https://jobs.en-in.teksystems.com/all-jobs>) | Locate the official candidate portal. Check role fit, geography and recipient before drafting. |
| agency-10 | [Xpheno](<https://www.xpheno.com/careers>) | Locate the official candidate portal. Check role fit, geography and recipient before drafting. |

## Code and documentation

| ID | Resource | Recorded use |
|---|---|---|
| R8 | [Agent research and outreach sources](<https://github.com/Rahul21sai/Job-pipeline/blob/3f4293c93c7f62fb45d44a6c95c1f7caece2d404/docs/research-decisions.md>) | Trace the source and its limits before adding a provider or automating an action. |
| R9 | [Application history](<https://github.com/Rahul21sai/Job-pipeline/blob/3f4293c93c7f62fb45d44a6c95c1f7caece2d404/docs/application-tracker.md>) | Count submitted applications from dated applicant confirmations. |
| R10 | [Collector status and recovery](<https://github.com/Rahul21sai/Job-pipeline/blob/3f4293c93c7f62fb45d44a6c95c1f7caece2d404/docs/collection.md>) | Check per-source schedules, account cursors, partial-run receipts and retries. |
| R11 | [Job catalog and identity](<https://github.com/Rahul21sai/Job-pipeline/blob/3f4293c93c7f62fb45d44a6c95c1f7caece2d404/docs/job-catalog.md>) | Use requisition and employer evidence before reconciling a publisher copy. |
| R13 | [Local résumé studio](<https://github.com/Rahul21sai/Job-pipeline/blob/3f4293c93c7f62fb45d44a6c95c1f7caece2d404/docs/resume-workspace.md>) | Inspect evidence-backed bullets, immutable versions, text coverage and PDF checks. |
| R14 | [Market and eligibility rules](<https://github.com/Rahul21sai/Job-pipeline/blob/3f4293c93c7f62fb45d44a6c95c1f7caece2d404/docs/market.md>) | Separate source date from first observation. Apply explicit location, pay and employer classification evidence. |
| R15 | [Owner connections and receipts](<https://github.com/Rahul21sai/Job-pipeline/blob/3f4293c93c7f62fb45d44a6c95c1f7caece2d404/docs/connections.md>) | Trace configured providers, delivery receipts, local exports and Notion reconciliation. |
| R12 | [RoleTrail repository baseline](<https://github.com/Rahul21sai/Job-pipeline/tree/3f4293c93c7f62fb45d44a6c95c1f7caece2d404>) | Use the pinned revision for code and test comparisons. Work from the target branch for development. |
| R16 | [Social intake and account grants](<https://github.com/Rahul21sai/Job-pipeline/blob/3f4293c93c7f62fb45d44a6c95c1f7caece2d404/docs/collection-architecture.md>) | Review intake permissions, research leads and shared-link provenance. |
| R17 | [Workflow agent and reviewed employer forms](<https://github.com/Rahul21sai/Job-pipeline/blob/3f4293c93c7f62fb45d44a6c95c1f7caece2d404/docs/workflow-agent.md>) | Understand per-job state, short-lived form packets and the employer submission handoff. |

## Companion material

| ID | Resource | Recorded use |
|---|---|---|
| R29 | [Claude workflow companion](<https://github.com/mayankjoshii/claude-job-skill>) | Group material by job, keep the employer ID and link, check the inbox for status. |
| R28 | [Hassan automation code](<https://github.com/AIwithhassan/ai-job-hunt-with-egolite>) | Preserve local outputs when spreadsheet delivery fails. |
| R32 | [n8n workflow guide](<https://roadsidecoder.hashnode.dev/i-built-a-job-hunting-bot-with-n8n-complete-guide>) | Study scheduled capture, extraction, ranking and selective alerts. Keep RoleTrail independent of n8n. |
| R30 | [Pratyush search code](<https://github.com/perryvegehan/PWP_jobhunt>) | Filter before model calls. Keep the daily read short. |
| R27 | [Six specialist agents code](<https://github.com/piyush-eon/multi-agent-ai-job-hunter>) | Keep the vacancy, evaluation, evidence and next task together. |
| R31 | [Six specialist agents notes](<https://notes.roadsidecoder.com/notes/claude-code-job-hunting-agents>) | Keep the vacancy, evaluation, evidence and next task together. |

## Design

| ID | Resource | Recorded use |
|---|---|---|
| design-1 | [Attio](<https://attio.com/help/reference/managing-your-data/views/create-and-manage-table-views>) | Keep compact records, editable columns and saved views. |
| design-2 | [Linear](<https://linear.app/docs/search>) | Maintain search, keyboard navigation and focus restoration. |
| design-4 | [Simplify](<https://simplify.jobs/>) | Keep the selected job attached to the résumé and application record. |
| design-3 | [Vercel](<https://vercel.com/docs/observability/runtime-logs>) | Use specific timestamps, useful failures and traceable outcomes. |

## Employer lead

| ID | Resource | Recorded use |
|---|---|---|
| R134 | [2Coms Consulting Pvt Ltd](<https://openings.2coms.com/jobs/join2coms>) | Shown on Apna in store and field-sales listings. Check the staffing company for genuine engineering roles before prioritizing. |
| R135 | [Actioneer](<https://jobs.dover.com/actioneer>) | Check the engineering team, canonical openings and relevant experience at this company. |
| R149 | DC Tech Consulting | Check issuer and requisition on the employer site, level and remote hiring countries before adding a job. |
| R162 | Fuze | Verify the employer identity, official posting and its hiring geography. The card alone does not show India eligibility. |

## Excluded claim

| ID | Resource | Recorded use |
|---|---|---|
| R150 | December hiring budget | No source for hiring season or budget allocation. Do not use as a ranking factor. |
| R189 | Northwind / Brightpath / Cobalt Labs | Illustration only. Exclude these fictional names from sourcing and hiring counts. |
| R193 | Paid label on five boards | A single graphic does not validate any current pricing or subscription requirement. |
| R222 | Unnamed government directory | The screenshot did not identify this directory. Keep it unresolved and exclude contact data. |
| R229 | ₹18.5L remote job | Exclude the unsupported pay anecdote from compensation comparisons. |

## Funding signal

| ID | Resource | Recorded use |
|---|---|---|
| guide-7 | [Entrackr feed](<https://entrackr.com/rss>) | Keep the publication URL and article date and deduplicate repeated funding announcements. |
| R125 | [Entrackr weekly reports](<https://entrackr.com/report/weekly-funding-report>) | Record date, source article, company, round, currency and amount if available. Deduplicate both reports across a round. Verify against founder/company/investor before quoting. Match to an open role or keep as speculative outreach. |
| guide-8 | [Inc42 feed](<https://inc42.com/feed/>) | Verify funding separately from the existence of an open role. |
| R127 | [Inc42 Funding Galore](<https://inc42.com/tag/funding-galore/>) | Record date, source article, company, round, currency and amount if available. Deduplicate both reports across a round. Verify against founder/company/investor before quoting. Match to an open role or keep as speculative outreach. |

## Historical listing

| ID | Resource | Recorded use |
|---|---|---|
| R122 | [Atlassian requisition 26676](<https://www.atlassian.com/company/careers/details/26676>) | Historical example of a backend title paired with frontend criteria. Route conflicting evidence to review. |
| guide-6 | [Parspec Ashby](<https://jobs.ashbyhq.com/parspec/33854703-7d89-4bf1-9a08-9555f22cd21b/>) | Historical example only. Recheck the employer board before saving. |
| R78 | [Siemens via Jobs in BLR](<https://jobsinblr.in/job/25638978/software-developer-engineer>) | Check the final destination. An intermediary link needs employer confirmation. |
| guide-5 | [Superapp Greenhouse](<https://job-boards.greenhouse.io/superapp/jobs/8859685002>) | Historical example only. Recheck the employer board before saving. |

## Job search

| ID | Resource | Recorded use |
|---|---|---|
| R137 | [Akademikernes Jobbank](<https://jobbank.dk/job/?act=find&page=1>) | Examples in an existing Danish-market assistant. Access, supported regions and terms are unverified. |
| R140 | [Apna](<https://apna.co/jobs/software-development-jobs-in-bengaluru>) | Search manually for eligible engineering roles. Check the actual employer posting. |
| R60 | [Cutshort](<https://cutshort.io/>) | Use native search for early-career engineering roles and recheck the official employer page. |
| catalog-cutshort | [Cutshort](<https://cutshort.io/jobs>) | Filter India technology openings by city, role and experience. Check the employer listing. |
| R151 | [Dynamite Jobs](<https://dynamitejobs.com/remote-jobs/development>) | Recheck job location, recruiter identity and official employer page. Ignore pricing and salary claims from the reel. |
| R154 | [Europe Remotely](<https://europeremotely.com>) | Historical directory entry. Check current availability and country restrictions before use. |
| R158 | [FlexJobs](<https://www.flexjobs.com>) | Historical directory entry. Check current availability and country restrictions before use. |
| R161 | [Freelancer](<https://www.freelancer.com>) | Historical directory entry. Check current availability and country restrictions before use. |
| catalog-glassdoor | [Glassdoor India](<https://www.glassdoor.co.in/Job/index.htm>) | Use company and job search to find leads. Verify the requisition and compensation with the employer. |
| catalog-himalayas | [Himalayas](<https://himalayas.app/jobs/countries/india>) | Browse remote jobs open to India and check the country and timezone on each listing. |
| guide-2 | [Himalayas India software search](<https://himalayas.app/jobs/countries/india/software-engineer>) | Review country and time-zone eligibility for each listing. |
| shared-domain | [hiring.cafe](<https://hiring.cafe/>) | Original domain spelling retained separately. Confirm the destination before use. |
| R64 | [HiringCafe](<https://hiringcafe.com/>) | Use native search and confirm each posting on the employer site. |
| R65 | [Indeed](<https://in.indeed.com/>) | Save the original listing with its job key. No signed-in scraping. |
| R66 | [Instahyre](<https://www.instahyre.com/>) | Use native search for early-career engineering roles and recheck the official employer page. |
| R176 | [Jobindex](<https://www.jobindex.dk/>) | Examples in an existing Danish-market assistant. Access, supported regions and terms are unverified. |
| R177 | [Jobnet](<https://workindenmark.jobnet.dk/find-job>) | Examples in an existing Danish-market assistant. Access, supported regions and terms are unverified. |
| R67 | [Jobright](<https://jobright.ai/>) | Compare matched roles to employer-listed countries and job IDs. |
| catalog-jobright | [Jobright](<https://jobright.ai/jobs>) | Check the location and hiring country on each matched role before saving the employer URL. |
| R68 | [Jobs in BLR](<https://jobsinblr.in/>) | Use saved public HTML or a copied detail page. Review the preview before importing. |
| guide-1 | [Jobs in BLR all jobs](<https://jobsinblr.in/jobs/>) | Use a public saved page for local preview and duplicate review. |
| R69 | [Jobs in BLR, 1–3 years](<https://jobsinblr.in/software-engineer-jobs/?exp=1-3>) | Test overlap with the all-jobs page using public saved material or a synthetic fixture. |
| R70 | [Jobs in the Wild](<https://jobsinthewild.tal.af/>) | The original review could not reach this source. Recheck before use. |
| R71 | [Jobs24x](<https://jobs24x.com/>) | Treat the public description as a lead. Paid listings remain untested. |
| R178 | [Jobspresso](<https://jobspresso.co>) | Historical directory entry. Check current availability and country restrictions before use. |
| R73 | [LinkedIn](<https://www.linkedin.com/>) | Use public links and native alerts. The owner sends their own messages. |
| R185 | [LinkedIn Jobs](<https://www.linkedin.com/jobs>) | Historical directory entry. Check current availability and country restrictions before use. |
| catalog-naukri | [Naukri](<https://www.naukri.com/>) | Use the site's India location and experience filters or its own job alerts. |
| R188 | [NoDesk](<https://nodesk.co>) | Historical directory entry. Check current availability and country restrictions before use. |
| R192 | [Outsourcely](<https://www.outsourcely.com>) | Historical directory entry. Check current availability and country restrictions before use. |
| R194 | [Pangian](<https://pangian.com>) | Historical directory entry. Check current availability and country restrictions before use. |
| R77 | [Remjobs](<https://remjobs.work/>) | The original review could not reach this source. Recheck before use. |
| R202 | [Remote OK](<https://remoteok.com>) | Historical directory entry. Check current availability and country restrictions before use. |
| R201 | [Remote OK Asia](<https://remoteok.com/asia>) | Historical directory entry. Check current availability and country restrictions before use. |
| R203 | [Remote Rocketship](<https://remoterocketship.com>) | Historical directory entry. Check current availability and country restrictions before use. |
| R204 | [Remote.co](<https://remote.co>) | Historical directory entry. Check current availability and country restrictions before use. |
| R205 | [Remote4Me](<https://remote4me.com>) | Historical directory entry. Check current availability and country restrictions before use. |
| R206 | [Remotees](<https://remotees.com>) | Historical directory entry. Check current availability and country restrictions before use. |
| R207 | [RemoteFreelance](<https://www.remotefreelance.com>) | Historical directory entry. Check current availability and country restrictions before use. |
| R208 | [RemoteHabits](<https://remotehabits.com>) | Historical directory entry. Check current availability and country restrictions before use. |
| R209 | [Remotive](<https://remotive.com>) | Historical directory entry. Check current availability and country restrictions before use. |
| R215 | [SimplyHired](<https://www.simplyhired.com>) | Historical directory entry. Check current availability and country restrictions before use. |
| R216 | [Skip The Drive](<https://www.skipthedrive.com>) | Historical directory entry. Check current availability and country restrictions before use. |
| R219 | [Stack Overflow Jobs](<https://stackoverflow.com/jobs>) | Historical directory entry. Check current availability and country restrictions before use. |
| R80 | [TechReferrals](<https://techreferrals.in/>) | Check whether the referral post maps to an active requisition before drafting a request. |
| R221 | [Toptal](<https://www.toptal.com>) | Historical directory entry. Check current availability and country restrictions before use. |
| R223 | [Virtual Vocations](<https://www.virtualvocations.com>) | Historical directory entry. Check current availability and country restrictions before use. |
| R83 | [We Work Remotely](<https://weworkremotely.com/>) | Confirm remote country and time-zone restrictions with the hiring company. |
| catalog-welcome-to-the-jungle | [Welcome to the Jungle](<https://www.welcometothejungle.com/en/jobs>) | Research employers and job listings, then check the hiring country and work arrangement. |
| R84 | [Wellfound](<https://wellfound.com/jobs>) | Use native search for early-career engineering roles and recheck the official employer page. |
| R138 | [Wellfound home](<https://wellfound.com>) | Historical directory entry. Check current availability and country restrictions before use. |
| catalog-workday | [Workday Careers](<https://workday.wd5.myworkdayjobs.com/Workday>) | Use this site for roles at Workday. For other employers, start from each company's careers page. |
| R227 | [Working Nomads](<https://www.workingnomads.com>) | Historical directory entry. Check current availability and country restrictions before use. |

## Optional connection

| ID | Resource | Recorded use |
|---|---|---|
| R61 | [Gmail and Calendar](<https://github.com/Rahul21sai/Job-pipeline/blob/3f4293c93c7f62fb45d44a6c95c1f7caece2d404/docs/inbox.md>) | Offer a selected mail-label import and individually confirmed calendar entries. |
| R75 | [Notion and Excel](<https://github.com/Rahul21sai/Job-pipeline/blob/3f4293c93c7f62fb45d44a6c95c1f7caece2d404/docs/connections.md>) | Notion has a review queue. Local sync is optional. Excel is a point-in-time export. |
| R81 | [Telegram](<https://telegram.org/>) | Forward links from the owner’s account. No arbitrary private chat access. |
| R85 | [WhatsApp](<https://www.whatsapp.com/>) | Save public links manually or separately configure an approved owner digest. |

## Portfolio

| ID | Resource | Recorded use |
|---|---|---|
| R89 R136 | [AI2 Incubator](<https://aihouse.vc/>) | The ai2incubator.com address redirected here. Founder programs and portfolio jobs are different. |
| R90 R139 | [Antler](<https://careers.antler.co/jobs>) | Filter to India or the eligible country and confirm the individual company’s listing. |
| R91 R152 | [Entrepreneurs First](<https://portfolio.joinef.com/jobs>) | Search Engineering and India separately. A remote label can still be country-restricted. |
| R92 R153 | [Entrepreneurs Roundtable Accelerator](<https://www.eranyc.com/jobs/>) | The page links to the startups themselves. Check original requisitions. |
| R93 R159 | [Forum Ventures](<https://www.forumvc.com/portfolio>) | Use the company pages to identify engineering teams, then confirm openings. |
| R94 R166 | [Gutter Capital](<https://www.gutter.cc/companies>) | Look up job boards for the portfolio companies. |
| R96 R180 | [LAUNCH](<https://launch.co/>) | Its Apply link is for founders. Start from an individual portfolio company for jobs. |
| R97 R186 | [MuckerLab](<https://mucker.com/accelerator/>) | Use Our Companies. Accelerator applications concern founders. |
| R95 R167 R172 | [SOSV, IndieBio and HAX](<https://sosv.com/portfolio/>) | Choose IndieBio or HAX in this shared portfolio. Confirm the target employer and its open positions. |
| R98 R228 | [Y Combinator](<https://www.ycombinator.com/jobs/role/all/bengaluru>) | Select engineering, check each employer’s level, location and working pattern. |

## Provider guide

| ID | Resource | Recorded use |
|---|---|---|
| R121 R141 | [Apollo People Search](<https://docs.apollo.io/reference/people-api-search>) | If authorized, review one relevant professional role at a time and keep provenance. |
| guide-3 | [Himalayas API reference](<https://himalayas.app/docs/remote-jobs-api>) | Confirm field names and paging before changing the configured adapter. |
| guide-4 | [Himalayas terms](<https://himalayas.app/terms>) | Check current use requirements and preserve attribution. |
| R128 | [LinkedIn automated activity policy](<https://www.linkedin.com/help/linkedin/answer/a1341543>) | Review the provider’s current terms when changing automation. Prefer a saved public link. |
| R129 | [Naukri email alerts](<https://resume.naukri.com/frequently-asked-questions-faq/how-to-create-free-job-alerts/>) | Use owner-selected job alerts and verify each destination. |

## Repository

| ID | Resource | Recorded use |
|---|---|---|
| R33 | [250CompanyList](<https://github.com/KushalVijay/250CompanyList>) | Research employer names. Require employer-specific role and pay evidence before using any figures. |
| R34 | [AI Job Search](<https://github.com/ai-job-search-dev/ai-job-search>) | Separate the job search, document preparation, application review, interview and outcome stages. |
| R35 | [AIHawk](<https://github.com/pillow34/aihawk>) | Link recurring application answers and the reviewed document version to one role. |
| R36 | [ApplyPilot](<https://github.com/ibarrajo/ApplyPilot>) | Compare the boundary between application preparation, form review and a real submission. |
| R37 | [career-ops](<https://github.com/career-ops-hq/career-ops>) | Design reference for an explicit apply/skip assessment with evidence and next actions. |
| R38 | [CareerPulse](<https://github.com/tcpsyn/CareerPulse>) | Study how status and next actions appear in an application timeline. |
| R39 | [CareerSync](<https://github.com/Tomiwajin/CareerSync>) | Compare the organization of employer mail by job and application. |
| R40 | [FreeHire](<https://github.com/strelov1/freehire>) | Compare employer monitoring and how a first observation is recorded. |
| R42 | [get_jobs](<https://github.com/loks666/get_jobs>) | Study notification patterns. Leave the China-specific platform workflow outside the India pilot. |
| R43 | [Job search tools topic](<https://github.com/topics/job-search-tools>) | An idea index. Review upstream licenses and behavior before importing code. |
| R55 | [Job-finder predecessor](<https://github.com/Rahul21sai/Job-finder>) | Look up the original Python, eligibility and PDF workflows. Continue implementation in Job-pipeline. |
| R44 | [JobHunt](<https://github.com/jamerst/JobHunt>) | Compare saved searches and employer monitoring. |
| R45 | [JobNavigator](<https://github.com/vesaias/JobNavigator>) | Compare the handoff from a search result to an application record. |
| R46 | [JobSentinel](<https://github.com/cboyd0319/JobSentinel>) | Study how search alerts and duplicates are surfaced. |
| R47 | [JobSpy](<https://github.com/speedyapply/JobSpy>) | Compare normalized listing fields and provenance. Check permitted access per source independently. |
| R48 | [JobSync](<https://github.com/Gsync/jobsync>) | Dashboard reference for a timeline linking jobs, resumes, contacts, tasks and interviews. A hosted model is a separate privacy decision even with a local database. |
| R49 | [JustHireMe](<https://github.com/vasu-devs/justhireme>) | Study local evidence storage and role-by-role screening. |
| R50 | [LangHire](<https://github.com/jaimaann/LangHire>) | Compare screening stages before deciding whether a model would add value. |
| R52 | [Reactive Resume](<https://github.com/reactive-resume/reactive-resume>) | Compare editing, document preview and readable export. |
| R53 | [ResumeSkills](<https://github.com/Paramchoudhary/ResumeSkills>) | Use only supported achievements. Check wording and reading order against the final PDF. |
| R51 | [Reverse Engineer Anything](<https://github.com/morluto/rea>) | Use isolated test cases to distinguish observed actions from guessed product behavior. |

## Research tool

| ID | Resource | Recorded use |
|---|---|---|
| R56 | [Aarivi](<https://aarivi.com/>) | Compare how relevant contacts are identified. Keep contact details under owner control. |
| R57 | [Application kit](<https://superprofile.bio/vp/job-application-kit>) | The description covers application materials and preparation. Paid files were not accessed. |
| R146 | [Cold Email Hall of Fame](<https://coldemails.world>) | Historical writing reference only. The original review could not verify its availability. |
| R124 | [Dossier](<https://dossier.aien.me/>) | Reviewed its self-hosted, fact-based resume and board tour. Useful privacy and UX reference. |
| R74 | [Monid](<https://monid.ai/lp/job-search>) | Review advertised search assistance. Validate any listing at the employer. |
| R76 | [PrepKit](<https://prepkit-arsh.web.app/#/guides>) | Select an interview guide by country and career stage. |
| catalog-prepkit | [PrepKit](<https://prepkit-arsh.web.app/>) | Open Guides and choose your region and career stage before preparing for interviews. |
| R131 | [Staying Ahead](<https://stayingahead.ai/linkedin>) | Treat this community registration page as a research reference. |
| R86 | [Wobo](<https://www.wobo.ai/>) | Compare the application review flow. Keep portal submission with the applicant. |

## Social channel

| ID | Resource | Recorded use |
|---|---|---|
| catalog-instagram | [Instagram](<https://www.instagram.com/>) | Save a public post or reel URL and the company name in the research inbox. Verify the original job or company announcement. |
| catalog-substack | [Substack](<https://substack.com/>) | Save the public newsletter article URL and its publication date in the research inbox. Confirm each hiring or funding claim at its source. |
| catalog-x | [X](<https://x.com/>) | Save the link to a public company or founder post in the research inbox. Verify the role through the employer before using it. |

## Social post

| ID | Resource | Recorded use |
|---|---|---|
| R100 | [ATS domain searches on X](<https://x.com/alfamohammed141/status/2128618605411717262>) | Research employer ATS domains. Verify individual listings on the employer’s own career site. |
| R99 | [Codebasics Instagram reel](<https://www.instagram.com/reel/DgsOMSaNudZ/>) | Include one relevant work sample in a referral request. No automatic posting. |
| R101 | [JustHireMe post on X](<https://x.com/Vasu_Devs/status/2051770363986825224>) | Use the linked project as a workflow reference. Verify any employer claims independently. |

## Startup search

| ID | Resource | Recorded use |
|---|---|---|
| R59 | [Bengaluru startup map](<https://www.bangalorestartupmap.com/>) | Identify local employers, then verify the careers URL on each employer’s own site. |
| R126 | [Hyderabad Startups Map](<https://hyderabadstartupsmap.lol/>) | Research Hyderabad companies and validate their official career pages. |
| R79 | [Startup maps](<https://startupsmap.co.in/>) | Build a company watchlist and follow the employer's careers page. A promotional partnership or funding round is a research signal only. |
| R130 | [StartupMap.in](<https://startupmap.in/startups-in/bangalore>) | Find Bengaluru companies and validate their official career pages. |
| R54 | [Startups Map jobs page](<https://startupsmap.co.in/jobs>) | Inspect founders’ posts as leads and seek the corresponding employer posting. |
| R132 | [Vahan profile](<https://www.bangalorestartupmap.com/company/vahan>) | Example of a directory jobs link leading to a search page. Current employer evidence is still required. |
| R82 | [VishnuAI](<https://www.vishnuai.in/ai-job-roles>) | Use AI company names as discovery leads and confirm relevant engineering openings. |
| R88 | [YC Jobs](<https://www.ycombinator.com/jobs>) | Use native search for early-career engineering roles and recheck the official employer page. |

## Tool mention

| ID | Resource | Recorded use |
|---|---|---|
| visual-9 | Applyish | Visual comparison only. No purchase, installation or account access required. |
| visual-7 | Careerflow | Visual comparison only. No purchase, installation or account access required. |
| R144 | Claude | Paired with Firecrawl in these frames. No service was configured. |
| R145 | Claude Code | Profile, search, drafting and review illustration. A model does not establish eligibility. |
| R147 | ColdMail Automation | Compare a reviewed one-to-one draft and follow-up. Skip third-party sending workflows. |
| R123 | [Distill](<https://distill.io>) | Optional public-page change detection reference. Review data sharing, cost and permitted use first. |
| R157 | Firecrawl | Candidate tool for public-source research. Plugin depiction does not establish authorization for a site. |
| R163 | GetProspect | Optional reference only. Choose an appropriate work contact linked to a real role. Avoid bulk importing or inferring recipients. |
| R164 | GMass | Reference from a screenshot. Keep campaign sending outside the pilot. |
| R170 | Hunter | Optional reference only. Choose an appropriate work contact linked to a real role. Avoid bulk importing or inferring recipients. |
| R174 | JobHunt historical release card | Measure time to first result and full scan duration. Preserve prior application history on rerank. |
| R175 | JobHunt Pipeline | A document offer alone does not establish runnable software or platform support. |
| visual-2 | Jobscan | Visual comparison only. No purchase, installation or account access required. |
| visual-6 | Kickresume | Visual comparison only. No purchase, installation or account access required. |
| visual-10 | n8n | Visual comparison only. No purchase, installation or account access required. |
| R187 | Naukri Autopilot | Skip automatic profile changes. Keep Naukri sessions and application decisions with the owner. |
| R197 | Prospeo | Optional reference only. Choose an appropriate work contact linked to a real role. Avoid bulk importing or inferring recipients. |
| visual-4 | Ramped | Visual comparison only. No purchase, installation or account access required. |
| R210 | RocketReach | Optional reference only. Choose an appropriate work contact linked to a real role. Avoid bulk importing or inferring recipients. |
| visual-1 | SignalHire | Visual comparison only. No purchase, installation or account access required. |
| visual-3 | Skillroads | Visual comparison only. No purchase, installation or account access required. |
| R217 | Skrapp | Optional reference only. Choose an appropriate work contact linked to a real role. Avoid bulk importing or inferring recipients. |
| visual-8 | Sonara | Visual comparison only. No purchase, installation or account access required. |
| R133 | [Visualping](<https://visualping.io>) | Optional public-page change detection reference. Review data sharing, cost and permitted use first. |
| visual-5 | Zety | Visual comparison only. No purchase, installation or account access required. |

## Walkthrough

| ID | Resource | Recorded use |
|---|---|---|
| R18 | [Aevy TV on Firecrawl](<https://www.youtube.com/shorts/PzJaG49GRtE>) | Collect structured fields and show missing skills. Start from the employer's structured data. Use a missing field as a review prompt. No hosted crawling account is required. |
| R19 | [Hassan’s automation](<https://www.youtube.com/watch?v=qs1dg_3jc7k>) | Retain local history when an external spreadsheet or mirror fails. |
| R20 | [LinkedIn profile settings](<https://youtu.be/_HQa19zR6Do>) | Use accurate searchable titles, location and relevant skill evidence. Visibility changes are the applicant’s decision. |
| R21 | [Mayank’s Claude workflow](<https://www.youtube.com/watch?v=V_OlWyt8g7I>) | Group the employer ID, official link, draft versions and submission evidence under one opening. |
| R22 | [Pratyush’s job search](<https://www.youtube.com/watch?v=hSDo59FppOU>) | Filter before model calls. Keep the daily read short. Evaluate location, role, seniority and years using explicit evidence. Inspect source failures alongside result counts. |
| R23 | [RoadsideCoder’s n8n flow](<https://www.youtube.com/watch?v=L5OmrG7z44c>) | Scheduled intake, extraction, ranking, one tracker row and selective alerts. Use Python and SQLite to preserve history even when a board or a notification service fails. |
| R24 | [Six specialist agents](<https://www.youtube.com/watch?v=isa55iH8aj4>) | Keep the vacancy, evaluation, evidence and next task together. Separate search, assessment, preparation, outreach, tracking and interview intake. Most decisions are deterministic. |
| R25 | [Somya on finding hiring managers](<https://www.youtube.com/shorts/AOgvN2ePeRM>) | A specific recipient and relevant reason make a draft useful. Keep contacts under applicant control. Avoid bulk profile harvesting. |
| R26 | [Vishal on Naukri](<https://www.youtube.com/watch?v=QpjOzO3Wrtk>) | Compare the profile with the job, show why jobs were skipped, require confirmation. Accept direct alert links. Let the applicant sign in, answer questions and submit. |

## Workflow idea

| ID | Resource | Recorded use |
|---|---|---|
| R143 | Case study | Use one genuine, shareable project with an outcome relevant to the recipient. The image is a generic marketing template. |
| R155 | Event | Mention a real talk or event and a specific takeaway only when verifiable. |
| R156 | Exploratory inquiry | When no confirmed opening exists, ask where a team publishes roles instead of claiming it is hiring. |
| R160 | Free value | Offer a useful observation or small public example, then ask whether sending more would help. |
| R169 | Hiring manager note | Mention a specific engineering need, a defensible piece of work and one short technical or team-fit question. |
| R190 | One follow-up | After a reasonable interval, reply once in the same thread if there is useful context to add. Respect a stop request. |
| R191 | One purpose per message | Pick a single request. Use one relevant work link. Avoid unsupported metrics, exaggerated subject lines or an unrelated pitch. |
| R195 | Post-application recruiter context | State the real submission date and requisition. Ask whether further material would be useful. Do not imply a referral or second submission. |
| R196 | Pre-application referral | Name the vacancy and proof of fit, and disclose that you have not applied. Check that referrals are possible before applying. |
| R198 | Readable section order | Check that clear section headings and text order survive PDF export. |
| R199 | Recently funded employers | Use funding as a prompt for employer research. Confirm hiring on a separate official page. |
| R220 | Thank-you and scheduling | Thank the recipient for a concrete detail. If invited to meet, supply available dates and one explicit timezone. |
| R224 | Warm connection | Use a concrete point from a public talk, project or conversation you personally observed. Keep the invitation brief. |
