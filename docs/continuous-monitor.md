# Get a job alert while the dashboard is closed

Use an [awake Windows computer or private Linux host without Docker](monitor-no-docker.md) for continuous monitoring. A Docker worker is also available on compatible hosts. A laptop that sleeps cannot keep checking. Each installation has its own history. Keep Telegram delivery active on one installation only.

## Start with five employers

| Employer | Board | Target interval |
| --- | --- | --- |
| HackerRank | `greenhouse:hackerrank` | 1 minute |
| Observe.AI | `greenhouse:observeai` | 1 minute |
| G2 | `ashby:g2` | 1 minute |
| Groww | `greenhouse:groww` | 3 minutes |
| Paytm | `lever:paytm` | 3 minutes |

These five starter boards are editable. The direct adapters use the employer's public [Greenhouse](https://developers.greenhouse.io/job-board.html), [Ashby](https://developers.ashbyhq.com/docs/public-job-posting-api) and [Lever](https://github.com/lever/postings-api) listings. Use intervals permitted by each source. Keep the fastest checks for companies you would apply to immediately. The separate, wider scan remains useful for discovering companies.

A posting visible at 09:00:20 on a board checked at 09:00 and 09:01 would be detected around 09:01 if both checks succeed. If the employer only exposes the opening to its public feed at 09:06, the worker cannot see it before then. A one-minute schedule averages about 30 seconds of waiting **after visibility** under evenly distributed arrivals and uninterrupted checks. Network time, pagination, rate limits, failed checks and Telegram delivery add time. Early application is a useful objective, with no guarantee of first place or a higher selection rate.

## From detection to applying

1. **Set your focus.** Use [Search preferences](http://127.0.0.1:8765/profile) in a local installation for SDE, backend, platform, applied AI and agentic engineering titles. Review the saved search list. The watcher applies early-career title rules, excludes QA and testing, and prioritizes India and remote India. An alert also needs a location your preferences support and no definite eligibility rejection. With `prepare` on, roles with an unclear location, including worldwide remote, stay in All jobs. They show **No alert · Check eligibility** in Priority monitor. An alert does not establish work authorization or compensation.
2. **Write your master once.** Create `private/priority-master.txt` in the checkout for your worker. Save verified UTF-8 plain text under 45,000 characters, with positions and dates on their own lines and one achievement per line starting with a hyphen and a space. The worker can save jobs without a master. No ICA key is necessary.
3. **Connect your private phone.** Follow the [worker setup](monitor-hosting.md). Run `check` and confirm the mode says `telegram`, use `test-alert` and check your phone. Start the continuous worker and confirm all selected boards have a last successful check. Use `preview` on your second machine.
4. **Open a fresh alert.** The message includes the employer link, role, location and available timestamps. Open the employer form immediately. In [Priority monitor](http://127.0.0.1:8765/monitor), select **Review draft** or **Review match** for captured jobs. Changes appear on refresh. For a headless server, use the private dashboard instructions below.
5. **Review and submit.** The worker runs local résumé preparation independently of delivery. Eligible, complete postings can produce an unapproved draft using existing evidence. Confirm availability, seniority, location, sponsorship and the final PDF. Submit through the employer's form and record the application in the tracker. Only the optional authorized application worker can send a queued application by email.

**First check is silent.** Run one normal catalog scan to inspect jobs already open. The worker alerts on newly observed matching IDs after its first complete snapshot. Known publication dates must be within the past 24 hours. Missing dates are labeled as first appearances. An old posting can surface without a reliable timestamp. A long outage can trigger a new baseline. The monitor honors existing watch reservations, including a prior daily schedule that can delay the first check by almost a day. Check **Next poll** before assuming coverage.

## Customize the shortlist

Use **Priority monitor → Edit coverage** to select boards, change intervals, switch to all-level Bengaluru tech discovery or enable [posting change alerts](monitor-no-docker.md). Restart the worker to apply saved changes.

In an activated Python environment, run `python -m jobfinder.monitor boards`. Docker users can run `roletrail_worker run --rm monitor boards` after the hosting setup. The included registry has 93 board identifiers. Only the selected boards are monitored. Availability of a listing and coverage of a company can change independently.

Copy `examples/monitor.example.json` to `private/monitor.json` only if you want to customize the starter settings. Each board maps to minutes. For example, this smaller list requires Telegram credentials before it can start.

```json
{
  "boards": {
    "greenhouse:hackerrank": 1,
    "ashby:g2": 2,
    "lever:paytm": 5
  },
  "delivery": "telegram",
  "prepare": true
}
```

The `boards` field replaces the default list. Set `prepare` to `false` for alerts without catalog capture or drafting. Set `delivery` to `preview` for a trial that saves observations. Switching that database to Telegram may release eligible pending matches from the last day. Restart after changes. The general collection schedule and its 15-minute field are separate from the continuous monitor.

## Compare crawler costs

**Use direct feeds first.** The default five boards consume zero crawler credits. For gaps, RoleTrail uses self-hosted [Crawl4AI](https://github.com/unclecode/crawl4ai) because its Python extraction strategy runs inside this worker. A bounded HTTP client retrieves an approved page and Crawl4AI extracts rows by CSS. There is no paid crawler account, browser session or inference cost for that path. You still supply compute, storage, bandwidth and maintenance.

| Option | Best fit | Cost driver |
| --- | --- | --- |
| Direct employer feeds | Frequent polling with stable IDs and structured descriptions | Worker and network use |
| Crawl4AI in RoleTrail | Up to 20 static public lists you can maintain | Same worker plus extraction time and selector upkeep |
| Firecrawl Cloud | Managed fetching for harder sites or a small trial | Credits per scrape and extra features |
| Self-hosted Firecrawl | Teams that already operate its service stack | Additional services and operations |

For 30 days, **10 pages every 15 minutes use 28,800 basic page checks**. At one credit per basic scrape, that fits Firecrawl's 100,000-credit Standard plan at $99 monthly. One page hourly uses 720, within the 1,000-credit free monthly allowance. Hobby includes 5,000 for $19 monthly. These are monthly list-price examples before tax and optional features. They exclude robots requests made by our own worker, changing content volume and add-ons. They compare basic scrapes only. A managed service can be cheaper at very low volume if it saves setup time. Both projects have self-hosted options.

Check [Firecrawl pricing](https://www.firecrawl.dev/pricing), [Firecrawl self-hosting](https://docs.firecrawl.dev/contributing/self-host) and [Crawl4AI CSS extraction](https://docs.crawl4ai.com/extraction/no-llm-strategies/). The optional connector supports up to 20 approved static hosts, each at 15 minutes or slower. Add only pages that pass the [career page checks](crawl-pages.md). Sign-in, JavaScript-only lists and scrolling pages are outside this implementation.

## Where RoleTrail helps

[Jobright](https://jobright.ai/) already offers matching, early alerts and autofill. [Simplify](https://simplify.jobs/copilot) offers form automation, application tracking and résumé help. Use RoleTrail when you want to choose specific employers, control the interval for each, inspect missed checks, prioritize India-based leads and keep your verified résumé on your own machine. A wider discovery service or browser assistant can still be valuable for coverage or repetitive forms.

Compare the same companies over two weeks. Record the same requisition ID on each service, when the employer first exposed it if known, the first alert on your phone and when you submitted. Track missed roles, irrelevant alerts, duplicates, median delay, slowest 5% and verified applications within five minutes. Missing timestamps stay unknown. A Telegram acknowledgment confirms acceptance by Telegram. It cannot prove when the phone displayed the alert.
