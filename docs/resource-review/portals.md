# Nine job-search links reviewed

Checked 15 December 2026. The nine URLs cover eight hostnames. Two provide usable public job listings for the local hourly scan. The remaining seven lead to restricted listings, research directories or personal outreach tools.

| Supplied link | Decision | Evidence and product lesson |
| --- | --- | --- |
| [ClanX](portals/clanx.md) | Connect | Public HTML exposed 26 distinct vacancy links. Keep remote eligibility separate from work mode. |
| [EarlyApply](portals/earlyapply.md) | Connect | A recent public snapshot contained 8,714 rows. 756 had India location evidence and a recent observation. Check individual destinations before import. |
| [Rozgar](portals/rozgar.md) | Manual | Its terms prohibit scraping. Give entry-level results a clear age filter. |
| [The Anti Job Board](portals/anti-job-board.md) | Manual | Its terms prohibit scraping. Keep drafted outreach under user control. |
| [Dropbox company page](portals/anti-job-board-dropbox.md) | Use existing employer feed | Show teams, locations and dates, and rely on Dropbox for current openings. |
| [Inroad](portals/inroad.md) | Research | The RSS feed contains guides. The terms prohibit scraping. Show when the source was last checked. |
| [GoGetJob](portals/gogetjob.md) | Manual | A résumé-driven outreach flow. Require review before sending anything. |
| [Hiring Right Now](portals/hiring-right-now.md) | Review destination | The policy request redirects off-domain. Keep the original source visible. |
| [AnyAPI YC W27](portals/anyapi-yc-w27.md) | Research | Startup hiring signals need a specific employer vacancy before counting as jobs. |

## How to verify

Each linked note records the source, test result, capabilities and limits. The checks used anonymous public requests, no account credentials, résumé uploads, applications or messages. A reachable page or permissive robots file alone does not establish permission to copy its listings. Counts are point-in-time observations before matching, cross-source deduplication and expiry checks.

The [connectors](../../jobfinder/discover/additional_portals.py) run locally. The [offline tests](../../tests/test_additional_portals.py) cover destination checks, partial pages, stale snapshots and date handling. From the repository root, run `python -m pytest -q tests/test_additional_portals.py`.
