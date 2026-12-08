# Finding jobs by market

Start the local dashboard with `python jf.py serve` and open **Job markets**. Run `python jf.py find` to collect jobs. A fresh checkout has a company watchlist and verified board registry, and may have no saved jobs. The three counts have different meanings. An employer on a watchlist has no implied current vacancy. A registered board is a discovery source whose latest poll can still fail. Saved postings remain historical records after a role closes.

Search by company or title and filter by work location, employer category, source or eligibility. Results are ordered by first discovery. The employer link opens the saved listing so you can verify the location, availability and application details. Keep the job number for tailoring with `python jf.py apply JOB_NUMBER`.

## Reading remote jobs

| Work location | Interpretation |
| --- | --- |
| India · local listing | An Indian location is listed. Work mode can be on-site, hybrid or unspecified. |
| Remote · India listed or worldwide | An Indian location is explicitly permitted, or the location says worldwide without qualifiers. Work authorization still needs checking. |
| Remote · US location | The employer gives a US work location. A US employer alone does not qualify a listing for this category. |
| Remote · other countries or regions | The listing names a non-Indian country or region, or lists the US with another non-Indian country. |
| Remote · country needs checking | Bare Remote, APAC, exclusions and conflicting conditions need individual review. |
| Outside India · local listing | A recognized overseas location is listed. |
| Work location unclear | Missing, unnamed or unrecognized location. |

The matcher handles common English labels and explicit residence requirements. It cannot certify payroll eligibility or interpret every job description. The initial eligibility check sends ambiguous remote locations to review. Run `python jf.py regate` locally to refresh older stored decisions.

## Employer categories and pay

**Startup** and **Fortune 500** use exact company identities with evidence links. Add verified records in your local market evidence manifest at `data/market-evidence.json`. For example, cite the company’s accelerator profile for a startup label or the applicable Fortune edition for a Fortune 500 label. A parent company’s rank does not transfer automatically to a subsidiary.

**Pay meets target** compares an employer’s published minimum annual base salary against your target in the same currency. Choose a threshold in your local environment, for example `JF_ANNUAL_BASE_INR=3000000` or `JF_ANNUAL_BASE_USD=150000`. Neither amount is a default. Thresholds can also be supplied in the manifest as `annual_base_targets`. There is no conversion between currencies. Community salary claims, bonuses, upper bounds, monthly salaries, and equity do not award a pay label.

The [Ashby adapter](https://developers.ashbyhq.com/docs/public-job-posting-api) requests published compensation and uses the lowest salary floor across comparable annual tiers. If the pay period or currency differs, the filter leaves pay unclassified. For other sources, manually reviewed base-pay evidence must match an exact job URL. Example local record (illustrative values):

```json
{
  "company": "Example Co",
  "kind": "annual_base",
  "as_of": "2026-12-08",
  "job_url": "https://example.org/jobs/42",
  "source_url": "https://example.org/jobs/42",
  "currency": "INR",
  "lower_bound": 3600000
}
```

**Unclassified** means no category is supported by the available evidence. The company might still be a strong target. Screenshot tiers and broad salary claims belong in the research queue until checked.

## Reading dates

**First seen** is when this installation first stored the posting. Importing an older vacancy can give it today's first-seen date. An employer publication date is displayed separately when available. Ashby reports its last publication. Greenhouse’s update date is displayed as updated. If the feed includes a separate first-publication date, both appear. Older rows retain their separate first-seen and update dates and gain first-publication evidence only on a later matching fetch. Workday’s relative dates are displayed as estimates because “30+ days” is rounded. Aggregator and feed dates are labeled as source dates.

The application does not promise to see every job or notify you ahead of every other candidate.
