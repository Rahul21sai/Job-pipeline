"""Job discovery: fan out across sources, dedupe, score.

Sources deliberately included: official APIs and public ATS boards only. Every
one of them is either documented by its vendor as public, or explicitly
permitted in that host's robots.txt:

  Greenhouse  "Job Board data is publicly available, so authentication is not
              required for any GET endpoints."          (their own docs)
  Lever       "These jobs may be scraped by third parties."
                                              (their own postings-api repo)
  Workday     robots.txt Allow: the career sites; /wday/cxs/ not disallowed
  Unstop      robots.txt Allow: /api/public/* AND explicitly whitelists
              anthropic-ai and Claude-Web
  AMD         robots.txt Allow: / with crawl-delay 5, which is honoured
  Careerjet   a sanctioned affiliate API
  Himalayas   public keyless search API for opt-in India and worldwide discovery

REFUSED_SOURCES below records what is deliberately NOT here and why, so each
gap stays an explicit decision rather than something that looks unfinished.
"""
from __future__ import annotations

from . import (adzuna, ats_boards, board_registry, careerjet, goldman, himalayas,
               internal_boards, manual, oracle_hcm, rss, unstop, workday)
from .base import JobPosting, ProfileSearchError, dedupe, fetch, html_to_text

__all__ = ["JobPosting", "dedupe", "fetch", "html_to_text", "manual",
           "adzuna", "ats_boards", "rss", "workday", "oracle_hcm",
           "internal_boards", "careerjet", "unstop", "goldman", "himalayas",
           "board_registry", "run_sources", "REFUSED_SOURCES"]


# Each entry is a source that could be added and is not. The reason travels
# with the refusal so a future reader does not read a gap as an oversight, or
# "fix" it.
REFUSED_SOURCES = {
    "linkedin":
        "User Agreement s8.2 prohibits automated access. It is also the "
        "account the job search itself depends on, and restriction is "
        "automated and arrives without warning. No read API has ever existed "
        "publicly.",
    "naukri":
        "robots.txt sets Disallow: / specifically for claudebot, Claude-User "
        "and Claude-SearchBot. Also recaptcha-gated behind a one-time-use "
        "nkparam frontend token.",
    "instahyre":
        "The API works and the ToS forbids exactly this, verbatim, despite a "
        "permissive robots.txt. robots.txt is not permission.",
    "uber":
        "403 'Missing csrf token.' A CSRF gate is a real access control, not "
        "an inconvenience.",
    "remote_first_boards":
        "RemoteOK, Remotive, Arbeitnow, Jobicy, We Work Remotely. "
        "Measured India coverage is effectively zero (RemoteOK 1 of 99, "
        "Remotive 18 jobs total with filters ignored, "
        "Arbeitnow 0 of 286, Jobicy absent from all 55 geo slugs) and "
        "Jobspresso's feed has been dead since Oct 2020. Integration effort "
        "with no return.",
    "smartrecruiters_breezy_probing":
        "Both answer HTTP 200 with an empty result set for ANY slug, "
        "including nonsense, so probing cannot distinguish 'not a customer' "
        "from 'no openings' and would manufacture false positives. Reachable "
        "by explicit slug, never by discovery.",
}


def workday_search_terms(profile) -> list[str]:
    """The profile's places, minus the two that make bad Workday search text.

    "Remote" matches nothing useful as free text. "India" is dropped because
    Workday's searchText is a substring match across title and location, and
    it pulls "Indiana - Indianapolis" into a budget of ~220 rows per call - the
    same collision research found with a Salesforce query for "Software
    Engineer India". The city names are what actually appear in India postings.
    """
    terms, seen = [], set()
    for place in getattr(profile, "locations", None) or []:
        key = (place or "").strip().lower()
        if key and key not in ("remote", "india") and key not in seen:
            seen.add(key)
            terms.append(place.strip())
    return terms or ["Bengaluru"]


def run_sources(profile, config_module,
                verbose: bool = True) -> tuple[list[JobPosting], list[str]]:
    """Query every configured source. Returns (postings, notes).

    A failing source never aborts the run; it appends a note. One dead board
    token should not cost the whole sweep.
    """
    postings: list[JobPosting] = []
    notes: list[str] = []

    # Boards and feeds are fetched concurrently: ~29 sequential HTTP round
    # trips against slow endpoints dominates the wall clock otherwise.
    tasks: list[tuple[str, object]] = []
    if adzuna.configured():
        tasks.append(("adzuna", lambda: adzuna.search_profile(profile, report_failures=True)))
    else:
        notes.append("adzuna skipped: ADZUNA_APP_ID / ADZUNA_APP_KEY not set")

    # config.py's hand-curated tokens, unioned with the boards resolved from the
    # five source PDFs by tools/probe_ats.py. The registry contributes 28 boards
    # config.py does not have, worth +483 India roles on top of its 292 - the
    # curated list is US-tech-centric and only 4% of what it fetches is in
    # India. Order is preserved and duplicates dropped, so a token in both is
    # fetched once.
    registry = board_registry.load()
    for kind, tokens in (("greenhouse", config_module.GREENHOUSE_BOARDS),
                         ("lever", config_module.LEVER_BOARDS),
                         ("ashby", config_module.ASHBY_BOARDS)):
        merged, seen = [], set()
        for token in list(tokens) + registry.get(kind, []):
            if token not in seen:
                seen.add(token)
                merged.append(token)
        extra = len(merged) - len(tokens)
        if not merged:
            notes.append(f"{kind}: no boards configured "
                         f"(add tokens to {kind.upper()}_BOARDS in config.py)")
            continue
        if extra:
            notes.append(f"{kind}: {len(tokens)} configured + {extra} from "
                         f"the verified registry")
        for token in merged:
            tasks.append((f"{kind}:{token}",
                          lambda k=kind, t=token: ats_boards.adapter(k)(t)))

    # Workday and Oracle HCM: the only route to the named target companies.
    # Probing Greenhouse, Lever and Ashby for JPMorgan, Goldman, Visa, Apple,
    # Salesforce, Shell and AMD returned 0 boards across 10 slug variants.
    #
    # Searched by location, not fetched whole. The adapter pages to a hard stop
    # of ~220 postings per call, and an unsearched call returns a tenant's
    # GLOBAL board in its own order - for Visa that was Serbian-speaking sales
    # reps and East Africa directors, 73 rows of which almost none were in
    # India, and the best-matched requisition found in research was never
    # fetched at all. Salesforce alone lists 1,522. One search per configured
    # place puts the India requisitions inside that budget instead of behind it.
    places = workday_search_terms(profile)
    for tenant, shard, site, company in workday.SEEDS:
        for place in places:
            tasks.append((f"workday:{tenant}:{place}",
                          lambda t=tenant, s=shard, si=site, c=company, p=place:
                          workday.jobs(t, s, si, c, p, configured_board=True)))
    for host, site_number, company in oracle_hcm.SEEDS:
        # limit=100 rather than the adapter's default 20: JPMorgan alone has
        # 1,666 requisitions, and sortBy=POSTING_DATES_DESC means a narrow page
        # silently truncates to the newest few on a first run.
        tasks.append((f"oracle:{company}",
                      lambda h=host, sn=site_number, c=company:
                      oracle_hcm.jobs(h, sn, c, limit=100)))

    # Goldman Sachs. Its own Oracle tenant rather than a row in oracle_hcm.SEEDS,
    # because the site number is not discoverable by probing: an unknown one
    # answers HTTP 200 with every site unioned and echoes the requested number
    # back verbatim, so the wrong answer looks healthy. The adapter carries the
    # one verified constant and its own docstring explaining how it was found.
    for host, site_number, company in goldman.SEEDS:
        tasks.append((f"goldman:{company}",
                      lambda h=host, sn=site_number, c=company:
                      goldman.jobs(h, sn, c, limit=100)))

    # Four companies with no third-party ATS. Queries are kept short on purpose:
    # each is one HTTP round trip per query per board, and the fit scorer plus
    # the eligibility gate do the narrowing afterwards.
    queries = ("software engineer", "ai engineer")
    for query in queries:
        tasks.append((f"amazon:{query}",
                      lambda q=query: internal_boards.amazon(q)))
        tasks.append((f"apple:{query}",
                      lambda q=query: internal_boards.apple(q)))
        tasks.append((f"amd:{query}",
                      lambda q=query: internal_boards.amd(q)))
    # Atlassian takes no query - one call returns every open job.
    tasks.append(("atlassian", lambda: internal_boards.atlassian(True)))

    # Careerjet is the widest free India net found (5,721 SDE Bengaluru hits),
    # but it needs a free affiliate key.
    if careerjet.configured():
        tasks.append(("careerjet",
                      lambda: careerjet.search_profile(profile, report_failures=True)))
    else:
        notes.append("careerjet skipped: CAREERJET_API_KEY not set "
                     "(free key at careerjet.com/partners/api)")

    for query in queries:
        tasks.append((f"unstop:{query}", lambda q=query: unstop.search(q)))

    # The earlier 0-of-20 Himalayas sample was from the general feed. The
    # public filtered API deliberately targets country=IN including worldwide.
    if getattr(config_module, "HIMALAYAS_ENABLED", False):
        tasks.append(("himalayas", himalayas.search))

    if config_module.RSS_FEEDS:
        for url in config_module.RSS_FEEDS:
            tasks.append((f"rss {url}", lambda u=url: rss.fetch_feed(u)))
    else:
        notes.append("rss: no feeds configured (add to RSS_FEEDS in config.py)")

    if tasks:
        import concurrent.futures

        workers = min(getattr(config_module, "DISCOVER_WORKERS", 8), len(tasks))
        with concurrent.futures.ThreadPoolExecutor(workers) as pool:
            futures = {pool.submit(fn): label for label, fn in tasks}
            for future in concurrent.futures.as_completed(futures):
                label = futures[future]
                try:
                    found = future.result()
                    postings += found
                    notes.append(f"{label}: {len(found)} posting(s)")
                except (himalayas.SearchError, workday.SearchError) as exc:
                    postings += exc.postings
                    notes.append(f"{label} failed: {exc}; preserved {len(exc.postings)} posting(s)")
                except ProfileSearchError as exc:
                    postings += exc.postings
                    if exc.successful:
                        notes.append(f"{label}: {len(exc.postings)} posting(s)")
                    notes.append(f"{label} failed: {exc}")
                except Exception as exc:  # noqa: BLE001 - surfaced as a note
                    notes.append(f"{label} failed: {exc}")

    notes.sort()
    return postings, notes
