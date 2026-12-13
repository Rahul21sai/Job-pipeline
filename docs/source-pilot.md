# India hiring source pilot

Use this local, opt-in check to see which Keka, Zoho Recruit and Workable postings add useful India opportunities to an existing RoleTrail workspace. It reads an owner-prepared CSV of public job details. It makes no network or model requests. There is no new polling schedule, automatic verification, outreach or application.

## Candidate boards

These public career pages were identified on 13 December 2026. The employer labels below are the exact CSV names. A page may require JavaScript or have no open roles. A listed company may hire outside India as well. Reopen each relevant posting via the employer's official careers page, confirm the tenant, work location and destination, and use only material you are permitted to save.

| Provider | Candidate employer | Accepted posting path |
| --- | --- | --- |
| Keka | [Metaplore Solutions](https://metaplore.keka.com/careers) | `/careers/jobdetails/ID` |
| Keka | [India Health Link Pvt Ltd](https://ihl.keka.com/careers) | `/careers/jobdetails/ID` |
| Keka | [Comprinno Technologies Pvt.Ltd](https://comprinno.keka.com/careers) | `/careers/jobdetails/ID` |
| Keka | [Poptech Growth Private Limited](https://popclub.keka.com/careers) | `/careers/jobdetails/ID` |
| Zoho Recruit | [Increff](https://increff.zohorecruit.com/jobs/Careers) | `/jobs/Careers/ID/role-slug` |
| Zoho Recruit | [AuxoAI Engineering Pvt. Ltd.](https://auxoai.zohorecruit.com/jobs/Careers) | `/jobs/Careers/ID/role-slug` |
| Zoho Recruit | [Community Empowerment Lab](https://celworld.zohorecruit.com/jobs/Careers) | `/jobs/Careers/ID/role-slug` |
| Workable | [Mercari, Inc. (India)](https://apply.workable.com/mercari-india/) | `/mercari-india/j/ID` |
| Workable | [Proximity Works](https://apply.workable.com/prox-works/) | `/prox-works/j/ID` |
| Workable | [Updraft](https://apply.workable.com/updraft/) | `/updraft/j/ID` |
| Workable | [AI Accountant](https://apply.workable.com/ai-accountant/) | `/ai-accountant/j/ID` |

Keka and Zoho Recruit use numeric posting IDs on the recognized paths. The Zoho job slug is optional. Workable uses an uppercase alphanumeric code and may append `/apply`. No private APIs or provider credentials are needed. If a site has no suitable export or no permitted feed, keep a manual research link. Do not infer permission to collect automatically from a working link.

## Run a preview

From the repository root, activate the local Python environment. Check the directory and print the CSV header.

```sh
python -m jobfinder.discover.review_sources --list
python -m jobfinder.discover.review_sources --template
```

Create `private/review.csv` in UTF-8 with one observation per line. Include the first five fields, plus any relevant optional columns. Quote values containing commas. Limit batches to 500 rows and 4 MB.

```csv
company,title,location,official_url,source_seen_at,posting_id,application_url,requirements
```

- Use the exact company label, title, location and original public job URL. Record your observation time as an ISO timestamp with a time zone, such as `2026-12-09T10:12:30+05:30`. A plain date works for counting only.
- The link determines the posting ID. If supplied, `posting_id` must agree. Include the actual `application_url` when shown. It must point to the same provider, tenant and posting. Unknown targets and unsupported query parameters require review. The importer removes `source` and `utm_*` parameters.
- Put approved public qualification evidence in `requirements` (up to 3,000 characters). Omit personal information, contact details, full application forms, attachments and credentials. Leave the field blank if unsure.

```sh
python -m jobfinder.discover.review_sources private/review.csv
```

The preview reads the current local ledger without creating one. To test separately, add `--db private/pilot.sqlite` to both commands. A fresh ledger has no existing feed coverage to compare. The profile still comes from this checkout.

## Interpret the result and import selectively

| Field | Meaning |
| --- | --- |
| `new` | New recognized board and posting ID against the catalog, discovery history and private research evidence. Different providers may still advertise the same underlying role. |
| `known` | Existing scoped ID, even if a provider changed the job slug. The existing record remains unchanged. |
| `duplicate` | Repeated observation within the file. The newest consistent row is retained. |
| `held` | Unsupported destination, invalid data or identity conflict. Check the original link and correct the indicated CSV row. |
| `new_passing_profile_only` | New postings that pass the existing deterministic profile rules using supplied evidence. Check the complete job before relying on this estimate. |
| `pilot_lead_seconds` | Existing discovery or catalog first-seen time minus the earliest supplied observation for the same board and posting ID. Positive means the supplied observation was earlier. Omitted without comparable timestamps. |

Review each row, remove unwanted rows and preview the revised file. The following command stores **all new valid rows**, including those requiring more eligibility checks, in the private research inbox. They also appear as imported observations in All jobs. An existing record is never upgraded to a verified or submitted job by this command.

```sh
python -m jobfinder.discover.review_sources private/review.csv --commit
```

Exit code 0 means no held rows. Exit code 1 means one or more held rows, even if the other new records were imported. Exit code 2 indicates invalid input or a database or configuration failure. Replay the file to check for zero additions. Review the new evidence in the dashboard and reopen the employer posting before acting.

Measure incremental, confirmed India-eligible roles per provider and compare overlapping observations using the same period and profile. Check for cross-provider duplicates manually. Only propose a scheduled adapter when the provider permits it and the pilot demonstrates useful additional coverage.

Run `python -m pytest tests/test_review_sources.py -q` for the offline regression suite.
