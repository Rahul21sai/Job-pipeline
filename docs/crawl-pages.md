# Monitor a public employer careers page

For the dashboard's full company register, hourly scan and browser fallback, see [Hourly careers-page coverage](crawl4ai-coverage.md). This guide covers the separate monitor connector.

Use this optional connector for a public HTML list on an employer's own domain when the normal board adapters do not cover it. Choose a page the employer allows you to monitor, with the full list in the original HTML and one stable link per job. A page that needs sign-in, a browser to populate jobs, infinite scrolling or pagination needs a different source.

The worker requests the host's robots policy and one page, then uses [Crawl4AI's CSS extraction](https://docs.crawl4ai.com/extraction/no-llm-strategies/) locally. It does not open listing links, run page scripts, download a browser, call a model or use a hosted crawler key. Keep this worker on a persistent computer or server outside Vercel.

## Try the Mozilla example

The example follows [Mozilla's open positions page](https://www.mozilla.org/en-US/careers/listings/) and its [public listing template](https://github.com/mozilla/bedrock/blob/main/bedrock/careers/templates/careers/listings.html). Selectors were tested on a local fixture with a matching table. The live page can change. Verify it with the preview below. Listing examples do not imply India eligibility.

From the repository root with the project virtual environment active, run the following commands. The copy step refuses to overwrite an existing configuration. If you already have this file, add the desired object to its `pages` list.

```sh
python -m pip install -r requirements-crawler.txt
python -c "from pathlib import Path; p=Path('private/crawl-pages.json'); p.parent.mkdir(exist_ok=True); p.open('xb').write(Path('examples/crawl-pages.example.json').read_bytes())"
python -m jobfinder.monitor check --preview
python -m jobfinder.monitor run --preview --once
python -m jobfinder.monitor status
```

The check validates configuration and dependency availability offline. The preview polls all due sources, including configured boards. It saves local observations without sending Telegram messages. The first successful poll establishes a silent baseline. Look for `page:mozilla` in the status output or open [Monitor](http://127.0.0.1:8765/monitor) with RoleTrail running. To monitor only the configured pages, set `"boards": {}` in `private/monitor.json` and keep at least one page enabled.

Keep `python -m jobfinder.monitor run --preview` running for local previews. Use `python -m jobfinder.monitor run` for normal operation after checking the selected delivery mode. With Telegram configured, normal operation may deliver eligible queued alerts. Restart the worker after edits. Remove a page entry or set `"pages": []` to stop monitoring it.

## Add another employer

Edit `private/crawl-pages.json` locally. Inspect the site's **page source**, identify a repeating job row and choose selectors relative to it. Each configured field must match exactly once inside every row. The example uses `#listings-positions tr.position` for each row, `td.title a` for the title and link, and `td.location` for the location.

| Field | Meaning |
| --- | --- |
| `slug`, `company`, `url` | Stable lowercase slug, employer name and approved public HTTPS page. Use a new slug for a different employer or list. |
| `interval_minutes` | Defaults to 30. Use 15 to 10,080 minutes, respecting the employer's limits. The example uses 60. |
| `row`, `title`, `link` | Required CSS selectors for each row, title text and the job anchor's `href`. Relative links resolve against the configured URL. The destination must share its hostname. |
| `location`, `description` | Optional selectors for the displayed location and a job summary. Omit fields the page does not consistently provide. |
| `id` | Optional selector for stable posting ID text. Otherwise the connector hashes the job URL after removing known tracking parameters. |
| `posted`, `deadline` | Optional selectors for `time` elements with ISO 8601 `datetime` attributes. Deadlines need a timezone. A date alone never establishes the posting time. |
| `total` | Optional selector for one numeric job count on the page. Use it when available to detect silently missing rows. |

## Failure handling and limits

One list per host and up to 20 hosts can be configured. Checks reject non-public DNS answers, redirects, unsupported content types, compressed responses, oversized or unfinished HTML, explicit next-page links, empty or oversized results, count mismatches, duplicate IDs and duplicate links. The prior complete snapshot stays available. The collector permits 300 rows and 2 MiB of HTML. It checks robots directives before requesting the page, waits for supported crawl delays and returns HTTP 429 cooldowns to the scheduler.

A site can change an unmarked subset of its HTML without announcing a new count. Check the number of rows against the employer page periodically. A true zero-opening response is held for review because it can also mean that a selector broke.

**Every HTML listing is a summary.** An alert is a prompt to inspect the employer posting. It does not trigger a résumé draft from a potentially incomplete description. Open the employer link and use the complete requirements in the résumé workspace before applying.

Run `python -m pytest tests/test_crawl_pages.py -q` to verify local fixtures. Install the optional requirements to run the real CSS and robots tests.
