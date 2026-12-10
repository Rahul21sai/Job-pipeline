# Job discovery

The broad scan checks configured public employer boards and enabled feeds. RoleTrail records when it first saw each job separately from the date reported by the source. The **Discovery sources** section in [Research inbox](workbench.md#using-research-sources) lists additional places to look manually.

## Remote roles open to India

Set `JF_HIMALAYAS_ENABLED=true` in your local `.env` to add Himalayas to dashboard scans, `jf find`, and the morning workbench. The published API works without a key. Searches use the India country filter, which includes worldwide jobs open to candidates in India. The earlier discovery review declined Himalayas after finding zero India matches in a 20-job sample. The filtered API targets the relevant subset directly. Himalayas also publishes an [India software engineering listing](https://himalayas.app/jobs/countries/india/software-engineer). [Himalayas API documentation](https://himalayas.app/api)

The scan makes at most six requests, covering up to two pages per role query. It stops on a request failure and keeps matches from pages already read. Searches exclude listings the source classifies as AI training and skip entries whose stated country or timezone restrictions exclude India. The results are a bounded sample. Explicit residence requirements in the job description still matter, and search responses can be cached by the provider for an hour. [Himalayas API reference](https://himalayas.app/docs/remote-jobs-api)

Listings carry a visible Himalayas source link and use the exact `applicationLink` from the API. The source timestamp records the last update. Listings disappear from active views and alerts at their reported expiry, while recorded applications retain their history. An employer can close a listing before that deadline. Keep any results within the private workflow. [Himalayas API terms](https://himalayas.app/terms)

## Public employer job descriptions

Workday's CXS list provides posting metadata. For postings that clear the initial title and location checks, RoleTrail uses the listed job path to fetch `jobPostingInfo.jobDescription` from the same Workday tenant. A complete detail response can also name the places behind a location count such as `2 Locations`.

JPMorgan Chase, American Express, and Goldman Sachs use the candidate-facing Oracle detail endpoint with `expand=all` for missing descriptions and list previews. RoleTrail reads the description, responsibilities, and qualifications fields. The saved click-through link stays on the employer posting, including Goldman's `higher.gs.com/roles/` pages.

Description requests run sequentially, at least half a second apart on each host, with a 20-request cap per host per scan. A throttled host stops receiving detail requests for that scan. Details are reused when the source URL and date match the saved copy. Failed or partial responses can leave jobs in **Needs review**. The automated detail lookup uses known employer or ATS hosts and rejects redirects. Use `jf find --no-fetch-jds` for a scan without additional detail requests, or `jf regate` to refresh saved eligibility offline. Add `--fetch-jds` to `regate` to fill saved descriptions as needed.

The broad scan also includes the verified [Superapp Greenhouse board](https://job-boards.greenhouse.io/superapp/jobs/8859685002) and [Parspec Ashby board](https://jobs.ashbyhq.com/parspec/33854703-7d89-4bf1-9a08-9555f22cd21b/).

## Role direction

Normal RoleTrail profiles rule out QA, SDET, quality assurance, and software engineering in test titles. A software development job can still pass when its description mentions writing tests, collaborating with QA, or owning product quality. Title phrases that describe a product area, such as search quality or A/B testing, can still match. A programmatic profile object with no `avoid_titles` policy retains the generic eligibility behavior. Use `jf regate` after upgrading to refresh saved verdicts.

## Manual leads

The catalog includes HiringCafe, Wellfound, Cutshort, Instahyre, Jobs in BLR, TechReferrals, Indeed, Jobright, Naukri, Workday, We Work Remotely, Welcome to the Jungle, Glassdoor, Startups Map, RemJobs, and public social sources. Browse those services directly and save an original public post or an employer posting through Research inbox. Use Telegram and WhatsApp channels you choose and save the public employer listing from any lead. Jobs in BLR and RemJobs are included as supplied leads whose availability still needs checking.
