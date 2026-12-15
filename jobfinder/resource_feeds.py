"""Public, keyless search feeds shared by the source check and local scheduler."""

from . import config
from .discover import himalayas, unstop


def portal_feeds(*, due_only=False):
    if (config.hosted() or config.DB_PATH != config.ROOT / "data" / "jobfinder.db"
            or not (config.ROOT / "private" / "company-review" / "enabled").is_file()):
        return []
    from .discover import additional_portals, page_feed, portal_search
    results = portal_search.feeds(due_only=due_only) + additional_portals.feeds(due_only=due_only)
    if (config.ROOT / "private" / "company-review" / "verified-jobs.jsonl").is_file():
        results.append(("page:verified", "Verified individual job pages", page_feed.read_verified))
    return results


def feeds():
    results = [
        (f"unstop:{term}", f"Unstop · {term}", lambda term=term: unstop.search(term))
        for term in ("software engineer", "ai engineer")
    ]
    if config.HIMALAYAS_ENABLED:
        results.append(("himalayas", "Himalayas · India and worldwide", himalayas.search))
    return results + portal_feeds()


def due_feeds():
    portals = {key for key, _, _ in portal_feeds()}
    due = {key for key, _, _ in portal_feeds(due_only=True)}
    return [row for row in feeds() if row[0] not in portals or row[0] in due]
