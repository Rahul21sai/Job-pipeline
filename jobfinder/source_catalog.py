"""Public research starting points for the dashboard. Reading this catalog is offline."""

from typing import NamedTuple


class _Source(NamedTuple):
    id: str
    name: str
    kind: str
    url: str
    how_to_use: str
    mode: str = "Manual"


_BOARD = "Job board"
_DIRECTORY = "Investor directory"
_SOCIAL = "Public social lead"

_SOURCES = (
    _Source("yc-jobs", "Y Combinator Jobs", _BOARD, "https://www.ycombinator.com/jobs",
            "Find engineering or AI roles across YC companies. Check the individual "
            "posting for seniority, location and where remote work is permitted."),
    _Source("yc-bengaluru", "Y Combinator Jobs in Bengaluru", _BOARD,
            "https://www.ycombinator.com/jobs/role/all/bengaluru",
            "Start with the Bengaluru filter. Check the role and work arrangement "
            "on the individual employer listing."),
    _Source("antler", "Antler portfolio jobs", _BOARD, "https://careers.antler.co/jobs",
            "Filter by role and hiring country. Confirm the posting and application "
            "link with the portfolio company."),
    _Source("entrepreneurs-first", "Entrepreneurs First portfolio jobs", _BOARD,
            "https://portfolio.joinef.com/jobs",
            "Search the portfolio by engineering role and location. Open the listing "
            "to check experience and any remote hiring restrictions."),
    _Source("entrepreneurs-roundtable", "Entrepreneurs Roundtable Accelerator", _DIRECTORY,
            "https://www.eranyc.com/jobs/",
            "Follow career links for portfolio companies. Look for a specific open "
            "role on the employer's site."),
    _Source("gutter-capital", "Gutter Capital", _DIRECTORY, "https://www.gutter.cc/companies",
            "Pick a portfolio company, then look up its official careers page."),
    _Source("sosv-indiebio", "SOSV / IndieBio", _DIRECTORY, "https://sosv.com/portfolio/",
            "Filter the shared SOSV directory to IndieBio. Check individual employers "
            "for software or data openings."),
    _Source("sosv-hax", "SOSV / HAX", _DIRECTORY, "https://sosv.com/portfolio/",
            "Filter the shared SOSV directory to HAX. Visit the selected employer "
            "to check which engineering disciplines it is recruiting for."),
    _Source("ai2-incubator", "AI2 Incubator / AI House", _DIRECTORY, "https://aihouse.vc/",
            "Use the incubator link to research companies. Check each company's "
            "career page before recording an opening."),
    _Source("forum-ventures", "Forum Ventures", _DIRECTORY, "https://www.forumvc.com/portfolio",
            "Use investor portfolio entries to find employers. Save a specific "
            "opening only after checking the employer's listing."),
    _Source("launch", "LAUNCH", _DIRECTORY, "https://launch.co/",
            "Explore portfolio companies and visit their careers pages. The program "
            "application on the investor site is for founders."),
    _Source("muckerlab", "MuckerLab", _DIRECTORY, "https://mucker.com/accelerator/",
            "Use Our Companies to identify employers. Confirm vacancies with each "
            "company. Accelerator applications are for founders."),
    _Source("x", "X", _SOCIAL, "https://x.com/",
            "Save the link to a public company or founder post in the research inbox. "
            "Verify the role through the employer before using it."),
    _Source("linkedin", "LinkedIn", _SOCIAL, "https://www.linkedin.com/",
            "Save a public hiring or company post URL yourself. Check the original "
            "employer listing for the requisition and application details."),
    _Source("substack", "Substack", _SOCIAL, "https://substack.com/",
            "Save the public newsletter article URL and its publication date in the "
            "research inbox. Confirm each hiring or funding claim at its source."),
    _Source("instagram", "Instagram", _SOCIAL, "https://www.instagram.com/",
            "Save a public post or reel URL and the company name in the research "
            "inbox. Verify the original job or company announcement."),
)


def discovery_sources() -> list[dict[str, str]]:
    """Return a fresh list of manual discovery sources in dashboard display order.

    Entries are research links. The caller can display or group them without
    initiating network requests, collecting contacts or creating job records.
    """
    return [source._asdict() for source in _SOURCES]
