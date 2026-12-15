"""Read-only projection of vacancy evidence. Publisher IDs never become employer IDs."""
from collections import defaultdict
from functools import lru_cache, wraps
import re
from urllib.parse import urlsplit

from . import config, market
from .discover.base import _normalise_key, canonical_job_url, employer_identity, from_employer

_SLUG = r"[a-zA-Z0-9]+(?:-[a-zA-Z0-9]+)*"
_UUID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
_YC = re.compile(rf"/companies/({_SLUG})/jobs/([A-Za-z0-9]+)(?:-{_SLUG})?")
_ASHBY = re.compile(rf"/({_SLUG})/({_UUID})(?:/application)?")
_MULTIPLE = "Multiple records claim the same posting link. Verify the employer requisitions."
_WEAK = "Similar role at this employer. A requisition or verified posting link is needed."
# Each projection resolves the same public posting URLs several times. Limit
# reuse to familiar listing shapes. Private links, userinfo, fragments, and
# arbitrary query values must never become long-lived cache keys.
_LISTING_URL = re.compile(
    r"https://(?:(?:job-)?boards(?:\.eu)?\.greenhouse\.io/[\w.-]+/jobs/[0-9]+"
    r"|jobs\.(?:ashbyhq\.com|(?:eu\.)?lever\.co)/[\w.-]+/[a-zA-Z0-9-]+"
    r"|[\w.-]+/[\w%/.,()+~-]*\?gh_jid=[0-9]+)", re.ASCII)


def _cache_board_url(resolve):
    cached = lru_cache(maxsize=32_768)(resolve)

    @wraps(resolve)
    def lookup(value):
        if (isinstance(value, str) and len(value) <= 2048 and not config.hosted()
                and _LISTING_URL.fullmatch(value)):
            return cached(value)
        return resolve(value)

    return lookup


def company_key(value):
    return " ".join((value or "").casefold().split())


def _job_link(value, host, pattern):
    """An unknown query, fragment, port or encoded path can change job identity."""
    if not isinstance(value, str) or not value or len(value) > 2048:
        return None
    if not value.isascii() or re.search(r"[\x00-\x20\x7f\\]", value) or "#" in value:
        return None
    parsed = urlsplit(canonical_job_url(value))
    try:
        original = urlsplit(value)
    except ValueError:
        return None
    if original.scheme != "https" or original.netloc.lower() != host or parsed.query:
        return None
    match = pattern.fullmatch(parsed.path)
    return match.groups() if match else None


def yc_link(value):
    info = _job_link(value, "www.ycombinator.com", _YC)
    return canonical_job_url(value) if info else ""


def ashby_link(value):
    info = _job_link(value, "jobs.ashbyhq.com", _ASHBY)
    return f"https://jobs.ashbyhq.com/{info[0]}/{info[1]}" if info else ""


def imported_link_evidence(official, candidate, publisher_id):
    """Retain a sanitized candidate, or a reason for review without the raw URL."""
    if not candidate:
        return {}
    publisher = yc_link(official)
    if not publisher:
        return {}
    if canonical_job_url(candidate) == publisher:
        return {}
    yc_tenant, code = _YC.fullmatch(urlsplit(publisher).path).groups()
    if code != publisher_id:
        return {"link_issue": "YC posting ID differs from the imported ID."}
    direct = ashby_link(candidate)
    if not direct:
        return {"link_issue": "Application destination is unverified."}
    if urlsplit(direct).path.split("/")[1].casefold() != yc_tenant.casefold():
        return {"link_issue": "Publisher and employer board tenants differ."}
    return {"application_url": direct, "publisher_url": publisher}


def preserve_link_evidence(previous, incoming, newest):
    """Enrich old records even when replayed. Inconsistent evidence holds the link."""
    result = dict(newest)
    if previous.get("official_identity_intact") or incoming.get("official_identity_intact"):
        result["official_identity_intact"] = True
    links = {record["application_url"] for record in (previous, incoming)
             if record.get("application_url")}
    for data in (previous, incoming):
        links.update(data.get("conflicting_urls", []))
    if links:
        result["application_url"] = sorted(links)[0]
        result["publisher_url"] = previous.get("publisher_url") or incoming.get("publisher_url")
    issue = incoming.get("link_issue") or previous.get("link_issue")
    if len(links) > 1:
        result["conflicting_urls"] = sorted(links)
        issue = "The publisher observation names conflicting application destinations."
    if issue:
        result["link_issue"] = issue
    return result


@_cache_board_url
def _public_key(url):
    # Match only known employer paths across changing slugs. An unfamiliar
    # query may contain a second identity, even on an otherwise known board.
    canonical = canonical_job_url(url)
    if not canonical:
        return ""
    parts = urlsplit(canonical)
    if parts.scheme != "https" or parts.query or parts.fragment:
        return canonical
    return employer_identity("", canonical) or canonical


@_cache_board_url
def public_alias_url(value):
    if known := yc_link(value) or ashby_link(value):
        return known
    canonical = canonical_job_url(market.public_link(value))
    if not canonical:
        return ""
    parts = urlsplit(canonical)
    # Only explicit employer observations can add these to the index. Keep
    # unfamiliar query values out of provider lookups and provenance aliases.
    return canonical if parts.scheme == "https" and not parts.fragment and not parts.query else ""


def _provenance(row):
    current = {"id": row["catalog_id"], "source": row["source"], "url": market.public_link(row.get("url")),
            "posting_id": row.get("req_id") or "", "first_seen": row["first_seen"],
            "last_seen": row["last_seen"]}
    observations = {(s["source"], s["url"]): {"id": row["catalog_id"], **s}
                    for s in row.get("source_history", ())}
    key = current["source"], public_alias_url(current["url"]) or current["url"]
    if key in observations:
        observations[key]["first_seen"] = min(current["first_seen"], observations[key]["first_seen"])
        observations[key]["last_seen"] = max(current["last_seen"], observations[key]["last_seen"])
    else:
        observations[key] = current
    return sorted(observations.values(), key=lambda sighting: (sighting["source"], sighting["url"]))


class AliasIndex:
    """Read-only verified URLs for one database snapshot, including conflict holds."""

    def __init__(self, rows):
        self._by_url = {}
        for row in rows:
            aliases = row["_cross_urls"]
            for url in aliases:
                key = company_key(row["company"]), url
                entry = (aliases, False) if len(aliases) > 1 and not row["identity_review"] else ((), True)
                existing = self._by_url.setdefault(key, entry)
                if existing != entry:
                    self._by_url[key] = ((), True)

    def lookup(self, company, url):
        normalized = public_alias_url(url)
        return self._by_url.get((company_key(company), normalized), ((), False))


def _corroborates(copy, employer, claim, publisher):
    tenant = urlsplit(claim).path.split("/")[1]
    return (
        copy.get("publisher_url") == publisher
        and imported_link_evidence(publisher, claim, copy.get("req_id")) == {
            "application_url": claim, "publisher_url": publisher}
        and employer["source"].lower() == "ashby:" + tenant.lower()
        and ashby_link(employer.get("url")) == claim
        and employer["catalog_id"] == employer_identity("", claim)
        and company_key(employer["title"]) == company_key(copy["title"])
    )


def _native_owners(rows, direct_by_req, reasons, cross_urls):
    # A native employer requisition can appear on more than one ATS. A
    # publisher's local ID or a board_posting_id alone cannot establish this.
    native_owner = {}
    for direct in direct_by_req.values():
        if len(direct) < 2:
            continue
        sources = {rows[k]["source"] for k in direct}
        titles = {company_key(rows[k]["title"]) for k in direct}
        if len(sources) != len(direct) or len(titles) != 1 or any(k in reasons for k in direct):
            for key in direct:
                reasons.setdefault(key, "Employer records disagree about a shared requisition.")
            continue
        primary = min(direct, key=lambda k: (not bool(rows[k].get("job_id")), k))
        for key in direct:
            native_owner[key] = primary
            if url := public_alias_url(rows[key].get("url")):
                cross_urls[key].add(url)
    return native_owner


def project(records):
    """Attach copies only to a unique direct observation. Raw rows and FKs stay intact."""
    rows = {row["catalog_id"]: row for row in records}
    direct_by_link = defaultdict(set)
    direct_by_req = defaultdict(set)
    display_groups = defaultdict(set)
    publishers = defaultdict(set)
    claims = defaultdict(set)
    reasons, destination, cross_urls = {}, {}, defaultdict(set)

    for key, row in rows.items():
        source, url, company = row["source"], row.get("url"), company_key(row["company"])
        display_groups[company, company_key(row["title"]), _normalise_key(row.get("location"))].add(key)
        if from_employer(source) and (link_key := _public_key(url)):
            direct_by_link[company, link_key].add(key)
        req = str(row.get("req_id") or "").strip()
        if company and req and from_employer(source) and key.startswith("board:"):
            direct_by_req[company, req].add(key)
        if source != "private_pack":
            continue
        if publisher := yc_link(url):
            publishers[company, publisher].add(key)
        if row.get("link_issue"):
            reasons[key] = row["link_issue"]
        for claim in [row.get("application_url"), *row.get("conflicting_urls", ())]:
            if claim and ashby_link(claim) == claim:
                claims[company, claim].add(key)
                cross_urls[key].add(claim)
        if publisher and (row.get("publisher_url") or row.get("link_issue")):
            cross_urls[key].add(publisher)

    for (company, claim), copies in claims.items():
        direct = direct_by_link[company, _public_key(claim)]
        if len(copies) != 1 or len(direct) != 1:
            reason = _MULTIPLE if len(copies) > 1 or len(direct) > 1 else "Awaiting a matching employer posting."
            reasons.update(dict.fromkeys(copies | direct, reason))
            continue
        copy_id, target_id = next(iter(copies)), next(iter(direct))
        copy, target = rows[copy_id], rows[target_id]
        publisher = yc_link(copy.get("url"))
        unique_publisher = publisher and len(publishers[company, publisher]) == 1
        if not unique_publisher or copy_id in reasons or not _corroborates(copy, target, claim, publisher):
            reasons.setdefault(copy_id, "Publisher and employer posting evidence disagree.")
            reasons[target_id] = reasons[copy_id]
        else:
            destination[copy_id] = target_id

    for key, row in rows.items():
        public = _public_key(row.get("url"))
        direct = direct_by_link[company_key(row["company"]), public] if public else set()
        if len(direct) > 1:
            reasons.update(dict.fromkeys(direct | {key}, _MULTIPLE))
        elif direct and key not in direct:
            target_id = next(iter(direct))
            target, pid = rows[target_id], row.get("req_id")
            # Independent publisher IDs (BLR, YC, etc.) are never interpreted
            # as employer requisitions. Only match the employer URL itself.
            if row["source"] == "private_pack" and not row.get("official_identity_intact"):
                reasons.setdefault(key, "The original employer URL needs verification before linking.")
            elif row["source"] == "private_pack" and pid and not (
                    employer_identity(target["source"], target["url"], pid) == target_id
                    or pid == target.get("req_id")):
                reasons[key] = "Imported ID differs from the employer requisition."
                reasons[target_id] = reasons[key]
            elif not from_employer(row["source"]) and not yc_link(row.get("url")):
                # An arbitrary matching URL can be a careers index. Require
                # either a recognized employer posting or its explicit native ID.
                if (public.startswith("board:") and target_id == public) or (
                        row["source"] == "private_pack" and pid and pid == target.get("req_id")):
                    destination[key] = target_id
                elif public.startswith("board:"):
                    reasons[key] = reasons[target_id] = "Employer posting ID conflicts with its URL."

    native_owner = _native_owners(rows, direct_by_req, reasons, cross_urls)
    members = defaultdict(list)
    for key in rows:
        owner = destination.get(key, key)
        owner = native_owner.get(owner, owner)
        if key in reasons or owner in reasons:
            owner = key
        members[owner].append(key)
    for peers in display_groups.values():
        if len(peers) < 2 or len({destination.get(k, k) for k in peers}) == 1:
            continue
        for key in peers:
            if not from_employer(rows[key]["source"]) and key not in destination:
                reasons.setdefault(key, _WEAK)

    for owner, keys in members.items():
        row = rows[owner].copy()
        keys = sorted(keys)
        row["alias_ids"] = tuple(keys)
        row["provenance"] = [observation for k in keys for observation in _provenance(rows[k])]
        row["identity_review"] = reasons.get(owner, "")
        urls = {u for k in keys for u in cross_urls[k]}
        # A direct board can change its URL slug while preserving the same
        # board identity. A pre-existing tracker may still use the older URL.
        observed_aliases = {public_alias_url(obs["url"]) for obs in row["provenance"]
                            if owner.startswith("board:") and _public_key(obs["url"]) == owner}
        observed_aliases.discard("")
        if len(observed_aliases) > 1:
            urls.update(observed_aliases)
        if row["identity_review"] and from_employer(row["source"]) and (direct := public_alias_url(row.get("url"))):
            urls.add(direct)
        row["_cross_urls"] = tuple(sorted(urls))
        row["first_seen"] = min(rows[k]["first_seen"] for k in keys)
        yield row
